using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Collections;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using Unity.Collections;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterVisualMountFit
    {
        public const string Folder="Logs/VisualMountFit";
        static double next;
        const string Key="Underwater.VisualMountFit.OwnedPlay";
        static double deadline;
        static UnderwaterVisualMountFit(){EditorApplication.update+=Poll;EditorApplication.playModeStateChanged+=State;}
        static void Poll()
        {
            if(EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.timeSinceStartup<next)return;next=EditorApplication.timeSinceStartup+.3;
            if(File.Exists(Folder+"/geometry.request")){File.Delete(Folder+"/geometry.request");Export();}
            if(File.Exists(Folder+"/fit.request") && !EditorApplication.isPlayingOrWillChangePlaymode){File.Delete(Folder+"/fit.request");ApplyFit();}
            if(File.Exists(Folder+"/review.request") && !EditorApplication.isPlayingOrWillChangePlaymode)
            {File.Delete(Folder+"/review.request");SessionState.SetBool(Key,true);EditorApplication.isPlaying=true;}
            if(SessionState.GetBool(Key,false) && EditorApplication.isPlaying && deadline>0 && EditorApplication.timeSinceStartup>deadline)
            {File.WriteAllText(Folder+"/timeout.txt",DateTime.Now.ToString("O"));EditorApplication.isPlaying=false;}
        }
        static void State(PlayModeStateChange state)
        {
            if(!SessionState.GetBool(Key,false))return;
            if(state==PlayModeStateChange.EnteredPlayMode){deadline=EditorApplication.timeSinceStartup+100;new GameObject("Measured CAD mount and mechanical audio verification").AddComponent<VisualMountAudioProbe>();}
            if(state==PlayModeStateChange.EnteredEditMode){SessionState.EraseBool(Key);deadline=0;}
        }
        public static FitData ReadFit()=>JsonUtility.FromJson<FitData>(File.ReadAllText(Folder+"/fit.json"));
        [MenuItem("Tools/Underwater/Presence Research/按 CAD 安装孔校准 WA100 四指")]
        public static void ApplyFit()
        {
            var scene=UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            if(EditorApplication.isPlayingOrWillChangePlaymode || scene.path!=UnderwaterRadarSurveyTools.ScenePath)throw new InvalidOperationException("Open the editable scene outside Play.");
            var fit=ReadFit();if(fit.rows.Length!=4 || fit.rows.Any(r=>r.inlierCount<40 || r.rmsMm>.01f))throw new InvalidOperationException("CAD cylinder evidence is missing or inaccurate.");
            Directory.CreateDirectory("Assets/Underwater/Backups");
            EditorSceneManager.SaveScene(scene,"Assets/Underwater/Backups/Survey-beforeCadMount-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".unity",true);
            var audit=new List<FitAudit>();
            foreach(var map in Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>())
            {
                var basis=map.GetComponentsInChildren<ArticulationBody>().First(b=>b.name=="base_link").transform;
                foreach(var row in fit.rows)
                {
                    var b=map.GetComponentsInChildren<ArticulationBody>().First(j=>j.name==row.link);var parent=b.transform.parent.GetComponentInParent<ArticulationBody>();
                    var before=b.transform.localPosition;Undo.RecordObject(b.transform,"Fit measured WA100 mounting cylinder");Undo.RecordObject(b,"Fit WA100 physical parent anchor");
                    b.transform.position=basis.TransformPoint(row.position);
                    b.matchAnchors=false;b.parentAnchorPosition=parent.transform.InverseTransformPoint(b.transform.TransformPoint(b.anchorPosition));
                    b.parentAnchorRotation=Quaternion.Inverse(parent.transform.rotation)*b.transform.rotation*b.anchorRotation;
                    EditorUtility.SetDirty(b);EditorUtility.SetDirty(b.transform);
                    audit.Add(new FitAudit{link=row.link,area=map.GetComponentInParent<PicoArmPoseDriver>().SeabedArea?"seabed":"pool",before=before,after=b.transform.localPosition,
                        mountGapM=Vector3.Distance(b.transform.TransformPoint(row.childMountLocal),basis.TransformPoint(row.mountCenter)),fitRmsMm=row.rmsMm});
                }
            }
            EditorSceneManager.MarkSceneDirty(scene);EditorSceneManager.SaveScene(scene);AssetDatabase.SaveAssets();
            File.WriteAllText(Folder+"/saved-fit.json",JsonUtility.ToJson(new FitAuditData{rows=audit.ToArray()},true));
        }
        [Serializable]public class FitRow{public string link;public Vector3 position,translation,mountCenter,childMountLocal;public float radiusMm,rmsMm;public int inlierCount;}
        [Serializable]public class FitData{public string method;public FitRow[] rows;}
        [Serializable]class FitAudit{public string link,area;public Vector3 before,after;public float mountGapM,fitRmsMm;}
        [Serializable]class FitAuditData{public FitAudit[] rows;}
        public static void Export()
        {
            Directory.CreateDirectory(Folder);
            var map=Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>().First(m=>m.GetComponentInParent<PicoArmPoseDriver>().SeabedArea);
            var basis=map.GetComponentsInChildren<ArticulationBody>().First(b=>b.name=="base_link").transform;
            var rows=new List<Geometry>();
            foreach(var filter in map.GetComponentsInChildren<MeshFilter>())
            {
                var renderer=filter.GetComponent<MeshRenderer>();if(!renderer || !filter.sharedMesh)continue;
                var link=filter.GetComponentInParent<ArticulationBody>();if(!link || !(link.name=="base_link" || link.name.EndsWith("Finger_L1")))continue;
                using(var data=MeshUtility.AcquireReadOnlyMeshData(filter.sharedMesh))
                using(var vertices=new NativeArray<Vector3>(filter.sharedMesh.vertexCount,Allocator.Temp))
                {
                    data[0].GetVertices(vertices);var points=new Vector3[vertices.Length];
                    for(int i=0;i<points.Length;i++)points[i]=basis.InverseTransformPoint(filter.transform.TransformPoint(vertices[i]));
                    rows.Add(new Geometry{name=filter.name,path=PathOf(filter.transform),link=link.name,mesh=AssetDatabase.GetAssetPath(filter.sharedMesh),
                        linkPosition=basis.InverseTransformPoint(link.transform.position),linkRotation=Quaternion.Inverse(basis.rotation)*link.transform.rotation,
                        anchor=link.anchorPosition,anchorRotation=link.anchorRotation,localPosition=filter.transform.localPosition,localRotation=filter.transform.localEulerAngles,points=points});
                }
            }
            File.WriteAllText(Folder+"/geometry.json",JsonUtility.ToJson(new Geometries{rows=rows.ToArray()}));
        }
        static string PathOf(Transform t)=>t.parent?PathOf(t.parent)+"/"+t.name:t.name;
        [Serializable]class Geometry{public string name,path,link,mesh;public Vector3 linkPosition,localPosition,localRotation,anchor;public Quaternion linkRotation,anchorRotation;public Vector3[] points;}
        [Serializable]class Geometries{public Geometry[] rows;}
    }

    public sealed class VisualMountAudioProbe:MonoBehaviour
    {
        readonly List<string> checks=new List<string>(),errors=new List<string>();
        float gap,maxAngleError,armPeak,fingerPeak,loadPeak,maxOnsetCpuMs,blockedEffort;
        void Check(bool ok,string label){(ok?checks:errors).Add(label);}
        void Log(string text,string stack,LogType type){if(type==LogType.Exception || type==LogType.Error)errors.Add(text);}
        IEnumerator Start()
        {
            Application.logMessageReceived+=Log;yield return new WaitForSecondsRealtime(2);
            var maps=FindObjectsOfType<Wa100UdexRealArticulationMapper>();var hand=maps.First(m=>m.GetComponentInParent<PicoArmPoseDriver>().SeabedArea);
            var motor=FindObjectOfType<UnderwaterMotor>();if(!motor.InSeabed)motor.SwitchArea();
            foreach(var m in maps){m.enabled=false;m.GetComponent<Wa100JointPoseHold>().TestCommands=true;m.GetComponentInParent<PicoArmPoseDriver>().enabled=false;}
            var loop=FindObjectOfType<UnderwaterActionPerceptionLoop>();loop.SetLoopEnabled(false);
            var sound=FindObjectOfType<UnderwaterSoundscape>();sound.muted=false;AudioListener.pause=false;AudioListener.volume=1;EditorUtility.audioMasterMute=false;
            var mechanical=FindObjectOfType<UnderwaterMotionAudio>();var natural=FindObjectOfType<UnderwaterNaturalPresence>();natural.SetEnhanced(true);natural.contactAudio=true;
            Check(mechanical && mechanical.fingerVolume>mechanical.armVolume,"Finger channel has higher gain than the arm channel");
            Check(UnderwaterMotionAudio.LoadDrive(8)>UnderwaterMotionAudio.LoadDrive(2) && UnderwaterMotionAudio.LoadDrive(2)>UnderwaterMotionAudio.LoadDrive(0),"Sustained load mapping is monotonic and silent at zero load");
            var fit=UnderwaterVisualMountFit.ReadFit();
            foreach(float target in new[]{0f,35f,65f,0f})
            {
                foreach(var m in maps)foreach(var j in m.JointMappings)if(j?.Joint && j.LinkName.Contains("Finger"))j.CurrentTarget=j.RequestedTarget=Mathf.Clamp(target,j.LowerLimitDegrees,j.UpperLimitDegrees);
                float end=Time.realtimeSinceStartup+1.3f;
                while(Time.realtimeSinceStartup<end)
                {fingerPeak=Mathf.Max(fingerPeak,mechanical.FingerDspPeak);maxOnsetCpuMs=Mathf.Max(maxOnsetCpuMs,(float)((mechanical.RequestedAt-mechanical.DetectedAt)*1000));yield return null;}
                foreach(var m in maps)
                {
                    var basis=m.GetComponentsInChildren<ArticulationBody>().First(b=>b.name=="base_link").transform;
                    foreach(var row in fit.rows)
                    {
                        var b=m.GetComponentsInChildren<ArticulationBody>().First(j=>j.name==row.link);
                        gap=Mathf.Max(gap,Vector3.Distance(b.transform.TransformPoint(row.childMountLocal),basis.TransformPoint(row.mountCenter)));
                    }
                    var hold=m.GetComponent<Wa100JointPoseHold>();foreach(var j in m.JointMappings)if(j?.Joint && j.Joint.dofCount==1)maxAngleError=Mathf.Max(maxAngleError,Mathf.Abs(Wa100JointPoseHold.ReadAngle(j)-hold.Accepted(j.Joint)));
                }
                if(target==0)Capture(hand,"mounted-open",false);if(target==65)Capture(hand,"mounted-flexed",true);
            }
            Check(gap<.001f,"Four measured CAD mounting centres stay attached within 1 mm through native articulation movement in both areas");
            Check(maxAngleError<.5f,"Native rigid servo tracks the accepted angle within 0.5 degrees");
            Check(fingerPeak>.002f,"Finger motion without contact produces nonzero DSP audio");
            yield return new WaitForSecondsRealtime(.15f);
            Check(mechanical.FingerLevel==0 && mechanical.ArmLevel==0,"Both mechanical channels settle silent at rest");
            var arm=hand.GetComponentInParent<PicoArmPoseDriver>();var joint=arm.Joints[0];var neutral=joint.localRotation;
            for(int i=0;i<35;i++){joint.localRotation=neutral*Quaternion.AngleAxis(i*.35f,Vector3.up);yield return null;armPeak=Mathf.Max(armPeak,mechanical.ArmDspPeak);}
            joint.localRotation=neutral;yield return new WaitForSecondsRealtime(.2f);
            Check(armPeak>.001f,"Arm movement without contact produces nonzero DSP audio");
            Check(sound.ambience && sound.ambience.isPlaying && sound.ambience.volume>0,"Water ambience keeps playing while both machines rest");
            Check(maxOnsetCpuMs<5,"Motion to audio parameter request uses the same CPU frame (speaker onset requires wearer check)");
            var mid=hand.JointMappings.First(j=>j.LinkName=="Middle_Finger_L1");var pivot=mid.Joint.transform.TransformPoint(mid.Joint.anchorPosition);
            var axis=mid.Joint.transform.TransformDirection(mid.Joint.anchorRotation*Wa100UdexRealArticulationMapper.AxisVector(mid));
            var fingerShape=mid.Joint.GetComponentsInChildren<Collider>().Where(c=>c.enabled && !c.isTrigger).OrderByDescending(c=>(c.bounds.center-pivot).sqrMagnitude).First();
            var blocker=GameObject.CreatePrimitive(PrimitiveType.Cube);blocker.name="Engineering fixture - real guarded finger contact";blocker.layer=10;
            blocker.transform.position=pivot+Quaternion.AngleAxis(35,axis)*(fingerShape.bounds.center-pivot);blocker.transform.localScale=Vector3.one*.025f;Physics.SyncTransforms();
            mid.CurrentTarget=mid.RequestedTarget=75;
            for(int i=0;i<65;i++){blockedEffort=Mathf.Max(blockedEffort,hand.GetComponent<Wa100JointPoseHold>().BlockedClosingEffort);yield return null;}
            Check(blockedEffort>.01f,"A real predictive finger collision guard preserves nonzero closing effort before native penetration");
            Destroy(blocker);mid.CurrentTarget=mid.RequestedTarget=0;yield return new WaitForSecondsRealtime(.4f);
            var camera=motor.origin.Camera.transform;
            loop.SetLoopEnabled(true);yield return null;
            var publish=typeof(UnderwaterActionPerceptionLoop).GetMethod("Publish",System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Instance);
            for(int i=0;i<48;i++)
            {
                publish.Invoke(loop,new object[]{new ActionContactObservation{source="scripted_geometry",producedAt=Time.realtimeSinceStartupAsDouble,dt=1/30f,contact=true,forceN=8,powerW=0,point=camera.position+camera.forward*.8f,seabed=true},"validation",false});
                loadPeak=Mathf.Max(loadPeak,natural.SharedAudioPeak);yield return null;
            }
            Check(natural.SharedLoadDrive>.8f && loadPeak>.005f,"Static 8 N virtual proxy load produces sustained DSP audio with zero motion/transient drive");
            natural.RenderSharedAudio(camera.position,0,0);Check(natural.SharedLoadDrive==0,"Contact release clears the load sound");
            Check(!sound.wearerConfirmedAudible,"Engineering tests do not invent a wearer audibility result");
            File.WriteAllText(UnderwaterVisualMountFit.Folder+"/review.json",JsonUtility.ToJson(new Report{localTime=DateTime.Now.ToString("O"),passed=errors.Count==0,checks=checks.ToArray(),errors=errors.ToArray(),maxMountGapM=gap,maxServoAngleErrorDeg=maxAngleError,armDspPeak=armPeak,fingerDspPeak=fingerPeak,loadDspPeak=loadPeak,motionCpuRequestMs=maxOnsetCpuMs,maxGuardedClosingEffort=blockedEffort,scope="Native Unity joints and synthesized audio DSP; no physical force measurement or human audibility/synchrony validation."},true));
            Application.logMessageReceived-=Log;EditorApplication.isPlaying=false;
        }
        static void Capture(Wa100UdexRealArticulationMapper map,string name,bool angled)
        {
            var renderers=map.GetComponentsInChildren<Renderer>();var layers=renderers.Select(r=>r.gameObject.layer).ToArray();foreach(var r in renderers)r.gameObject.layer=30;
            var basis=map.GetComponentsInChildren<ArticulationBody>().First(b=>b.name=="base_link").transform;
            var go=new GameObject("Actual calibrated WA100 geometry capture");var c=go.AddComponent<Camera>();c.enabled=false;c.stereoTargetEye=StereoTargetEyeMask.None;c.GetUniversalAdditionalCameraData().allowXRRendering=false;
            float scale=Mathf.Max(basis.lossyScale.x,basis.lossyScale.y,basis.lossyScale.z);
            c.cullingMask=1<<30;c.clearFlags=CameraClearFlags.SolidColor;c.backgroundColor=new Color(.075f,.09f,.12f);c.nearClipPlane=.01f;c.orthographic=true;c.orthographicSize=.145f*scale;
            var center=basis.TransformPoint(new Vector3(0,.185f,0));var offset=basis.TransformDirection(angled?new Vector3(.40f,.13f,.22f):new Vector3(.45f,.04f,.08f))*scale;c.transform.SetPositionAndRotation(center+offset,Quaternion.LookRotation(-offset,basis.up));
            bool fog=RenderSettings.fog;var ambient=RenderSettings.ambientLight;var mode=RenderSettings.ambientMode;RenderSettings.fog=false;RenderSettings.ambientMode=AmbientMode.Flat;RenderSettings.ambientLight=Color.white*.22f;
            var rendererData=AssetDatabase.LoadAssetAtPath<UniversalRendererData>("Assets/Underwater/Settings/UnderwaterRenderer.asset");var water=rendererData.rendererFeatures.OfType<UnderwaterHorizonFeature>().FirstOrDefault();bool waterActive=water && water.isActive;if(water)water.SetActive(false);
            var existingLights=FindObjectsOfType<Light>();var masks=existingLights.Select(l=>l.cullingMask).ToArray();foreach(var l in existingLights)l.cullingMask&=~(1<<30);
            var lamp=new GameObject("CAD capture soft key");var light=lamp.AddComponent<Light>();light.type=LightType.Directional;light.intensity=1.0f;light.cullingMask=1<<30;lamp.transform.rotation=Quaternion.LookRotation(-offset+ basis.up*.08f,basis.up);
            var target=new RenderTexture(1400,1200,24,RenderTextureFormat.ARGB32);target.Create();c.targetTexture=target;var old=RenderTexture.active;var pixels=new Texture2D(1400,1200,TextureFormat.RGB24,false);
            try{RenderPipeline.SubmitRenderRequest(c,new UniversalRenderPipeline.SingleCameraRequest{destination=target});RenderTexture.active=target;pixels.ReadPixels(new Rect(0,0,1400,1200),0,0);pixels.Apply();File.WriteAllBytes(UnderwaterVisualMountFit.Folder+"/"+name+".png",pixels.EncodeToPNG());}
            finally{for(int i=0;i<renderers.Length;i++)renderers[i].gameObject.layer=layers[i];for(int i=0;i<existingLights.Length;i++)if(existingLights[i])existingLights[i].cullingMask=masks[i];if(water)water.SetActive(waterActive);RenderSettings.fog=fog;RenderSettings.ambientLight=ambient;RenderSettings.ambientMode=mode;RenderTexture.active=old;c.targetTexture=null;target.Release();Destroy(target);Destroy(pixels);Destroy(go);Destroy(lamp);}
        }
        void OnDestroy(){Application.logMessageReceived-=Log;}
        [Serializable]class Report{public string localTime,scope;public bool passed;public string[] checks,errors;public float maxMountGapM,maxServoAngleErrorDeg,armDspPeak,fingerDspPeak,loadDspPeak,motionCpuRequestMs,maxGuardedClosingEffort;}
    }
}
