using System;
using System.Collections.Generic;
using System.Collections;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Xml.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterAudioHandRepair
    {
        public const string Folder="Logs/AudioHandRepair";
        static double next;
        const string Key="Underwater.AudioHandRepair.OwnedPlay";
        static double deadline;
        static UnderwaterAudioHandRepair(){EditorApplication.update+=Poll;EditorApplication.playModeStateChanged+=State;}
        static void Poll()
        {
            if(EditorApplication.timeSinceStartup<next || EditorApplication.isCompiling || EditorApplication.isUpdating)return;next=EditorApplication.timeSinceStartup+.3;
            if(File.Exists(Folder+"/audit.request")){File.Delete(Folder+"/audit.request");Snapshot("audit");}
            if(File.Exists(Folder+"/repair.request") && !EditorApplication.isPlayingOrWillChangePlaymode){File.Delete(Folder+"/repair.request");Repair();}
            if(File.Exists(Folder+"/review.request") && !EditorApplication.isPlayingOrWillChangePlaymode)
            {string mode=File.ReadAllText(Folder+"/review.request").Trim();File.Delete(Folder+"/review.request");SessionState.SetString(Key+".mode",mode);SessionState.SetBool(Key,true);EditorApplication.isPlaying=true;}
            if(SessionState.GetBool(Key,false) && EditorApplication.isPlaying && deadline>0 && EditorApplication.timeSinceStartup>deadline)
            {File.WriteAllText(Folder+"/timeout.txt",DateTime.Now.ToString("O"));EditorApplication.isPlaying=false;}
        }
        static void State(PlayModeStateChange state)
        {
            if(!SessionState.GetBool(Key,false))return;
            if(state==PlayModeStateChange.EnteredPlayMode)
            {string mode=SessionState.GetString(Key+".mode","");deadline=EditorApplication.timeSinceStartup+(mode=="listen"?180:100);var probe=new GameObject("Audio and rigid hand validation").AddComponent<AudioHandRepairProbe>();probe.before=mode=="before";probe.audition=mode=="listen";}
            if(state==PlayModeStateChange.EnteredEditMode){SessionState.EraseBool(Key);deadline=0;}
        }
        public static void Repair()
        {
            // R09 supersedes the original URDF reset: the CAD visual frame
            // requires measured mounting-cylinder registration.
            UnderwaterVisualMountFit.ApplyFit();
            EditorUtility.audioMasterMute=false;
        }
        public static Dictionary<string,(Vector3 position,Quaternion rotation)> RestFrames()
        {
            var result=new Dictionary<string,(Vector3,Quaternion)>();
            var xml=XDocument.Load("Assets/WA100_R_URDF.urdf");
            foreach(var joint in xml.Root.Elements("joint"))
            {
                string child=(string)joint.Element("child")?.Attribute("link");if(child==null || !child.Contains("Finger"))continue;
                Vector3 xyz=Vector((string)joint.Element("origin")?.Attribute("xyz"));Vector3 rpy=Vector((string)joint.Element("origin")?.Attribute("rpy"));
                result[child]=(new Vector3(-xyz.y,xyz.z,xyz.x),Quaternion.Euler(new Vector3(rpy.y,-rpy.z,-rpy.x)*Mathf.Rad2Deg));
            }
            return result;
        }
        static Vector3 Vector(string text)
        {var values=(text??"0 0 0").Split(new[]{' '},StringSplitOptions.RemoveEmptyEntries).Select(s=>float.Parse(s,CultureInfo.InvariantCulture)).ToArray();return new Vector3(values[0],values[1],values[2]);}
        public static void Snapshot(string name)
        {
            Directory.CreateDirectory(Folder);var rest=RestFrames();var rows=new List<Row>();
            foreach(var map in Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>())
            foreach(var body in map.GetComponentsInChildren<ArticulationBody>())if(rest.TryGetValue(body.name,out var expected))
            {
                var parent=body.transform.parent.GetComponentInParent<ArticulationBody>();
                rows.Add(new Row{hand=map.transform.root.name,link=body.name,playing=Application.isPlaying,local=body.transform.localPosition,expected=expected.position,
                    localDegrees=body.transform.localEulerAngles,expectedDegrees=expected.rotation.eulerAngles,
                    restPositionError=Vector3.Distance(body.transform.localPosition,expected.position),restAngleError=Quaternion.Angle(body.transform.localRotation,expected.rotation),
                    anchorGap=parent?Vector3.Distance(body.transform.TransformPoint(body.anchorPosition),parent.transform.TransformPoint(body.parentAnchorPosition)):0,
                    scale=body.transform.lossyScale,anchor=body.anchorPosition,parentAnchor=body.parentAnchorPosition});
            }
            File.WriteAllText(Folder+"/"+name+".json",JsonUtility.ToJson(new Report{localTime=DateTime.Now.ToString("O"),rows=rows.ToArray()},true));
        }
        [Serializable]class Row{public string hand,link;public bool playing;public Vector3 local,expected,localDegrees,expectedDegrees,scale,anchor,parentAnchor;public float restPositionError,restAngleError,anchorGap;}
        [Serializable]class Report{public string localTime;public Row[] rows;}
    }

    public sealed class AudioHandRepairProbe:MonoBehaviour
    {
        public bool before;
        public bool audition;
        readonly List<string> checks=new List<string>(),errors=new List<string>();
        float maxGap,maxPositionError,maxAngleError,peak;
        void Check(bool ok,string label){(ok?checks:errors).Add(label);}
        void Log(string text,string stack,LogType type){if(type==LogType.Exception || type==LogType.Error)errors.Add(text);}
        IEnumerator Start()
        {
            Application.logMessageReceived+=Log;yield return new WaitForSecondsRealtime(2);
            if(audition)
            {
                var listenSound=FindObjectOfType<UnderwaterSoundscape>();var listenNatural=FindObjectOfType<UnderwaterNaturalPresence>();var listenMotor=FindObjectOfType<UnderwaterMotor>();
                UnderwaterActionPerceptionWindow.Apply(0,FindObjectOfType<UnderwaterPresenceExperiment>(),FindObjectOfType<UnderwaterActionPerceptionLoop>());
                UnderwaterActionPerceptionWindow.Open();
                yield return new WaitForSecondsRealtime(8);listenSound.TestSound();
                File.WriteAllText(UnderwaterAudioHandRepair.Folder+"/audition-phase.txt","Left/right route test playing");
                yield return new WaitForSecondsRealtime(4);listenNatural.PreviewContactAudio(listenMotor.origin.Camera.transform.position,listenMotor.origin.Camera.transform.forward);
                yield return new WaitForSecondsRealtime(8.3f);File.WriteAllText(UnderwaterAudioHandRepair.Folder+"/audition-phase.txt","Contact test playing");
                yield return new WaitForSecondsRealtime(3);File.WriteAllText(UnderwaterAudioHandRepair.Folder+"/audition-phase.txt","Ready for wearer result. Right trigger repeats route test; panel repeats contact test.");
                yield break;
            }
            var recorder=FindObjectOfType<UnderwaterPresenceExperiment>();UnderwaterBaselineValidationWindow.ApplyBaseline(recorder);
            var maps=FindObjectsOfType<Wa100UdexRealArticulationMapper>();
            foreach(var map in maps)
            {
                map.enabled=false;var servo=map.GetComponent<Wa100JointPoseHold>();servo.TestCommands=true;
                foreach(var m in map.JointMappings)if(m!=null)m.CurrentTarget=m.RequestedTarget=0;
                var arm=map.GetComponentInParent<PicoArmPoseDriver>();if(arm)arm.enabled=false;
            }
            yield return new WaitForSecondsRealtime(.6f);
            UnderwaterAudioHandRepair.Snapshot(before?"before-runtime":"after-runtime");
            var hand=maps.First(m=>m.GetComponentInParent<PicoArmPoseDriver>().SeabedArea);
            Capture(hand,before?"before-front":"after-front",1);Capture(hand,before?"before-back":"after-back",-1);
            if(before){Finish();yield break;}
            var rest=UnderwaterAudioHandRepair.RestFrames();
            foreach(float target in new[]{35f,65f,0f})
            {
                foreach(var map in maps)foreach(var m in map.JointMappings)if(m!=null && m.LinkName.Contains("Finger"))m.CurrentTarget=m.RequestedTarget=Mathf.Clamp(target,m.LowerLimitDegrees,m.UpperLimitDegrees);
                yield return new WaitForSecondsRealtime(1.3f);
                foreach(var map in maps)
                {
                    var servo=map.GetComponent<Wa100JointPoseHold>();Check(servo.rigidPositionServo,"Native position servo active: "+map.GetComponentInParent<PicoArmPoseDriver>().SeabedArea+" at "+target);
                    foreach(var m in map.JointMappings)if(m?.Joint && rest.TryGetValue(m.LinkName,out var expected))
                    {
                        var b=m.Joint;var parent=b.transform.parent.GetComponentInParent<ArticulationBody>();
                        maxPositionError=Mathf.Max(maxPositionError,Vector3.Distance(b.transform.localPosition,expected.position));
                        maxGap=Mathf.Max(maxGap,Vector3.Distance(b.transform.TransformPoint(b.anchorPosition),parent.transform.TransformPoint(b.parentAnchorPosition)));
                        maxAngleError=Mathf.Max(maxAngleError,Mathf.Abs(Wa100JointPoseHold.ReadAngle(m)-servo.Accepted(b)));
                    }
                }
                if(target==65)Capture(hand,"after-closed",1);
            }
            var editAudit=JsonUtility.FromJson<RestAudit>(File.ReadAllText(UnderwaterAudioHandRepair.Folder+"/after-repair.json"));
            Check(editAudit.rows.All(r=>r.restPositionError<.000001f && r.restAngleError<.001f),"Saved four-finger assembly matches URDF within 1 micrometre and 0.001 degrees");
            // The saved rest geometry is tested separately above. The native
            // mounted PhysX mechanism has a stated 1 mm dynamic seam budget;
            // do not confuse that numerical solver tolerance with the old 5 cm offset.
            Check(maxPositionError<.001f,"Dynamic finger translations stay within the 1 mm solver budget");
            Check(maxGap<.001f,"Dynamic anchor seam gap stays within the 1 mm solver budget");
            Check(maxAngleError<.5f,"Actual joint angle tracks the collision-accepted rigid servo command");
            Check(maps.All(m=>m.SmoothingSpeed==0),"Glove command mapping has no additional exponential smoothing lag");
            var motor=FindObjectOfType<UnderwaterMotor>();var natural=FindObjectOfType<UnderwaterNaturalPresence>();var sound=FindObjectOfType<UnderwaterSoundscape>();
            natural.SetEnhanced(true);natural.contactAudio=true;sound.muted=false;AudioListener.volume=1;AudioListener.pause=false;EditorUtility.audioMasterMute=false;
            natural.PreviewContactAudio(motor.origin.Camera.transform.position,motor.origin.Camera.transform.forward);
            yield return new WaitForSecondsRealtime(8.4f);
            File.WriteAllText(UnderwaterAudioHandRepair.Folder+"/phase.txt","contact-audio");
            for(int i=0;i<28;i++){peak=Mathf.Max(peak,natural.SharedAudioPeak);yield return new WaitForSecondsRealtime(.07f);}
            Check(peak>.005f,"Shared contact audio produces measurable Unity DSP samples at calibrated level");
            Check(!sound.wearerConfirmedAudible,"Engineering audio generation does not mark a wearer as having heard it");
            natural.StopLoopAudio();Finish();
        }
        void Capture(Wa100UdexRealArticulationMapper map,string name,int side)
        {
            var renderers=map.GetComponentsInChildren<Renderer>();var bounds=renderers[0].bounds;foreach(var r in renderers)bounds.Encapsulate(r.bounds);
            var layers=renderers.Select(r=>r.gameObject.layer).ToArray();for(int i=0;i<renderers.Length;i++)renderers[i].gameObject.layer=30;
            var root=map.GetComponentsInChildren<ArticulationBody>().First(b=>b.isRoot).transform;
            Vector3 position=bounds.center+root.TransformDirection(new Vector3(side,.27f,.3f)).normalized*Mathf.Max(.35f,bounds.size.magnitude*1.7f);
            var go=new GameObject("Isolated actual WA100 assembly view");var camera=go.AddComponent<Camera>();camera.enabled=false;camera.stereoTargetEye=StereoTargetEyeMask.None;
            camera.GetUniversalAdditionalCameraData().allowXRRendering=false;camera.cullingMask=1<<30;camera.clearFlags=CameraClearFlags.SolidColor;camera.backgroundColor=new Color(.07f,.10f,.12f);camera.nearClipPlane=.01f;camera.fieldOfView=38;
            camera.transform.SetPositionAndRotation(position,Quaternion.LookRotation(bounds.center-position,root.up));
            var target=new RenderTexture(1200,1000,24,RenderTextureFormat.ARGB32);target.Create();camera.targetTexture=target;
            var old=RenderTexture.active;var pixels=new Texture2D(1200,1000,TextureFormat.RGB24,false);
            try{RenderPipeline.SubmitRenderRequest(camera,new UniversalRenderPipeline.SingleCameraRequest{destination=target});RenderTexture.active=target;pixels.ReadPixels(new Rect(0,0,1200,1000),0,0);pixels.Apply();File.WriteAllBytes(UnderwaterAudioHandRepair.Folder+"/"+name+".png",pixels.EncodeToPNG());}
            finally{for(int i=0;i<renderers.Length;i++)renderers[i].gameObject.layer=layers[i];RenderTexture.active=old;camera.targetTexture=null;target.Release();Destroy(target);Destroy(pixels);Destroy(go);}
        }
        void Finish()
        {
            File.WriteAllText(UnderwaterAudioHandRepair.Folder+"/"+(before?"before-review":"review")+".json",JsonUtility.ToJson(new Report{localTime=DateTime.Now.ToString("O"),passed=errors.Count==0,
                checks=checks.ToArray(),errors=errors.ToArray(),maxAnchorGapM=maxGap,maxUrdfPositionErrorM=maxPositionError,maxServoAngleErrorDeg=maxAngleError,audioDspPeak=peak,
                scope="Actual Unity native joints and DSP; no wearer audibility or real robot force measurement."},true));
            Application.logMessageReceived-=Log;EditorApplication.isPlaying=false;
        }
        void OnDestroy(){Application.logMessageReceived-=Log;}
        [Serializable]class Report{public string localTime,scope;public bool passed;public string[] checks,errors;public float maxAnchorGapM,maxUrdfPositionErrorM,maxServoAngleErrorDeg,audioDspPeak;}
        [Serializable]class RestAudit{public RestRow[] rows;}
        [Serializable]class RestRow{public float restPositionError,restAngleError;}
    }
}
