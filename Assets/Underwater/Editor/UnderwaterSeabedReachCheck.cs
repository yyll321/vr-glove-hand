using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterSeabedReachCheck
    {
        const string PlayKey = "Underwater.SeabedReachCheck";

        static UnderwaterSeabedReachCheck()
        {
            EditorApplication.playModeStateChanged += state =>
            {
                if (state != PlayModeStateChange.EnteredPlayMode || !SessionState.GetBool(PlayKey, false))
                    return;
                SessionState.EraseBool(PlayKey);
                new GameObject("Synthetic Seabed controller reach check").AddComponent<UnderwaterSeabedReachProbe>();
            };
        }

        public static void Run()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Exit Play before starting the Seabed reach check.");
            SessionState.SetBool(PlayKey, true);
            UnderwaterPhysicsTestMode.Enter();
        }
    }

    sealed class UnderwaterSeabedReachProbe : MonoBehaviour
    {
        const float StepSeconds = 1f / 60f;
        static readonly Vector3 Origin = new Vector3(.2f, 1.1f, .4f);

        [Serializable]
        sealed class Sample
        {
            public Vector3 wrist, tool;
            public float visualMinY, colliderMinY, visualClearance, colliderClearance, sandHeightAtLowestClearance, insertionDepth, dentDepth, solidSupportTop;
            public string lowestCollider, handGuard, armGuard;
            public bool blocked;
        }

        [Serializable]
        sealed class Result
        {
            public string route;
            public Sample initial, firstBlocked, deepest, final, afterLift;
            public float peakDent, scratchTravel;
            public int contactSamplesBeforeScratch, contactSamplesAfterScratch;
            public bool hitSand, leftScratch, retainedDent;
        }

        [Serializable]
        sealed class Report
        {
            public string time, scope;
            public bool passed;
            public Result[] routes;
        }

        IEnumerator Start()
        {
            var motor = Object.FindObjectOfType<UnderwaterMotor>();
            if (!motor.InSeabed) motor.SwitchArea();
            motor.enabled = false;
            var task = Object.FindObjectsOfType<UnderwaterGraspTask>().Single(t => t.arm.SeabedArea);
            var arm = task.arm;
            var bench = task.GetComponentInChildren<UnderwaterGraspBench>();
            arm.enabled = false;
            task.glove.enabled = false;
            foreach (var controller in arm.PreviousControllers)
                if (controller) controller.enabled = false;
            arm.ResolveBindings();
            var rotations = arm.Joints.Select(joint => joint.localRotation).ToArray();
            var hand = arm.Contact.Hand;
            var renderers = hand.GetComponentsInChildren<MeshRenderer>().Where(r => r.enabled).ToArray();
            var colliders = hand.GetComponentsInChildren<Collider>().Where(c => c.enabled && !c.isTrigger).ToArray();
            var routes = new List<Result>();
            yield return new WaitForSecondsRealtime(4);

            for (int direction = -1; direction <= 1; direction++)
            {
                for (int j = 0; j < rotations.Length; j++) arm.Joints[j].localRotation = rotations[j];
                hand.SyncMountedRoot();
                Physics.SyncTransforms();
                arm.ApplyControllerPose(Origin, Quaternion.identity, false, StepSeconds);
                bench.deformable.ResetImpressions();
                var start = Measure(arm, bench, renderers, colliders);
                var run = new Result
                {
                    route = direction == 0 ? "down from saved pose" : (direction < 0 ? "left" : "right") + " then down",
                    initial = start,
                    deepest = start,
                };
                routes.Add(run);
                if (direction != 0)
                    for (int clutch = 0; clutch < 2; clutch++)
                        yield return Move(Vector3.right * direction * .13f, 140, true);
                int stalled = 0;
                for (int clutch = 0; clutch < 12; clutch++)
                {
                    float before = arm.ControlledPosition.y;
                    yield return Move(Vector3.down * .15f, 145, true);
                    if (run.peakDent > .012f) break;
                    stalled = Mathf.Abs(before - arm.ControlledPosition.y) < .001f ? stalled + 1 : 0;
                    if (stalled >= 2) break;
                }
                run.final = Measure(arm, bench, renderers, colliders);
                run.hitSand = run.deepest.colliderClearance < 0 && run.peakDent > .002f;
                if (run.hitSand)
                {
                    Vector3 scratchStart = arm.ControlledPosition;
                    run.contactSamplesBeforeScratch = bench.deformable.ActiveSamples;
                    yield return Move(new Vector3(.12f, -.03f, 0), 150, false);
                    Vector3 scratchEnd = arm.ControlledPosition;
                    run.scratchTravel = new Vector2(scratchEnd.x - scratchStart.x, scratchEnd.z - scratchStart.z).magnitude;
                    run.contactSamplesAfterScratch = bench.deformable.ActiveSamples;
                    run.leftScratch = run.scratchTravel > .02f && run.contactSamplesAfterScratch > run.contactSamplesBeforeScratch;
                    for (int clutch = 0; clutch < 4; clutch++)
                    {
                        yield return Move(Vector3.up * .15f, 145, false);
                        run.afterLift = Measure(arm, bench, renderers, colliders);
                        if (run.afterLift.colliderClearance > .025f) break;
                    }
                    run.retainedDent = run.afterLift.colliderClearance > .01f && run.afterLift.dentDepth > .002f;
                }

                IEnumerator Move(Vector3 displacement, int frames, bool measureDescent)
                {
                    var raw = arm.TrackingOrigin.InverseTransformDirection(displacement);
                    arm.ApplyControllerPose(Origin, Quaternion.identity, false, StepSeconds);
                    arm.ApplyControllerPose(Origin, Quaternion.identity, true, StepSeconds);
                    for (int frame = 1; frame <= frames; frame++)
                    {
                        arm.ApplyControllerPose(Origin + raw * Mathf.Min(1, frame / 50f), Quaternion.identity, true, StepSeconds);
                        if ((frame & 3) == 0) yield return null;
                        if (!measureDescent) continue;
                        if ((frame & 3) != 0 && (!arm.SurfaceContact || run.firstBlocked != null)) continue;
                        var sample = Measure(arm, bench, renderers, colliders);
                        if (sample.blocked && run.firstBlocked == null) run.firstBlocked = sample;
                        if (sample.colliderClearance < run.deepest.colliderClearance) run.deepest = sample;
                        run.peakDent = Mathf.Max(run.peakDent, sample.dentDepth);
                    }
                }
            }

            const string directory = "Logs/SeabedReach";
            Directory.CreateDirectory(directory);
            File.WriteAllText(directory + "/results.json", JsonUtility.ToJson(new Report
            {
                time = DateTime.Now.ToString("O"),
                scope = "Synthetic controller poses through production mapping and IK, with saved scene targets and both guards.",
                passed = routes[1].hitSand && routes[1].leftScratch && routes[1].retainedDent,
                routes = routes.ToArray(),
            }, true));
            EditorApplication.isPlaying = false;
        }

        static Sample Measure(PicoArmPoseDriver arm, UnderwaterGraspBench bench, MeshRenderer[] renderers, Collider[] colliders)
        {
            var sand = bench.deformable;
            var result = new Sample
            {
                wrist = arm.Wrist.position,
                tool = arm.ControlledPosition,
                visualMinY = float.MaxValue,
                colliderMinY = float.MaxValue,
                visualClearance = float.MaxValue,
                colliderClearance = float.MaxValue,
                blocked = arm.SurfaceContact,
                handGuard = arm.Contact.SurfaceName,
                armGuard = arm.WholeArmContact.LastSurface,
                insertionDepth = bench.LastInsertionDepth,
                dentDepth = sand.DeepestDent,
                solidSupportTop = bench.support.bounds.max.y,
            };
            foreach (var mesh in renderers)
            {
                var bounds = mesh.bounds;
                result.visualMinY = Mathf.Min(result.visualMinY, bounds.min.y);
                result.visualClearance = Mathf.Min(result.visualClearance, bounds.min.y - sand.RestHeightAt(bounds.center));
            }
            foreach (var collider in colliders)
            {
                var bounds = collider.bounds;
                result.colliderMinY = Mathf.Min(result.colliderMinY, bounds.min.y);
                float height = sand.RestHeightAt(bounds.center);
                float clearance = bounds.min.y - height;
                if (clearance >= result.colliderClearance) continue;
                result.colliderClearance = clearance;
                result.sandHeightAtLowestClearance = height;
                result.lowestCollider = UnderwaterHandSceneAudit.Path(collider.transform);
            }
            return result;
        }
    }
}
