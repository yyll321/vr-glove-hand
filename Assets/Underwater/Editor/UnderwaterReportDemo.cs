using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public sealed class UnderwaterReportDemo:EditorWindow
    {
        readonly string[] judgments={"未测","通过","失败"};
        int display,trace,silt,light,audio;
        Vector2 scroll;
        string wearerNotes="",saveMessage="";
        [MenuItem("Tools/Underwater/Presence Research/明日汇报演示（R06）")]
        public static void Open(){var window=GetWindow<UnderwaterReportDemo>("汇报演示 R06");window.minSize=new Vector2(560,600);}
        void OnInspectorUpdate(){Repaint();}
        void OnGUI()
        {
            scroll=EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.HelpBox("先进入 Play。原版/增强版只切换本轮新增效果。划沙和落物按钮是可重复的脚本演示，不计为真人完成任务。",MessageType.Info);
            var natural=Object.FindObjectOfType<UnderwaterNaturalPresence>();
            var recorder=Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            using(new EditorGUI.DisabledScope(!Application.isPlaying || !natural || (recorder && recorder.Recording)))
            {
                if(GUILayout.Button("1. 原版（本轮增强关闭）",GUILayout.Height(30)))Apply(false);
                if(GUILayout.Button("2. 增强版（无振动，自然视觉＋声音）",GUILayout.Height(34)))Apply(true);
                if(GUILayout.Button("3. 切换泳池 / 海底（与左手 X 相同）"))Object.FindObjectOfType<UnderwaterMotor>()?.SwitchArea();
                if(GUILayout.Button("前往沙台观察位（主动传送）"))
                {
                    var motor=Object.FindObjectOfType<UnderwaterMotor>();var bench=Playback().Bench();
                    Vector3 center=bench.deformable.transform.position;
                    motor.origin.MoveCameraToWorldLocation(center+new Vector3(.6f,.85f,-.95f));
                    motor.origin.MatchOriginUpCameraForward(Vector3.up,Vector3.ProjectOnPlane(center-motor.origin.Camera.transform.position,Vector3.up).normalized);
                    var body=motor.GetComponent<Rigidbody>();body.position=motor.transform.position;body.rotation=motor.transform.rotation;body.velocity=Vector3.zero;Physics.SyncTransforms();
                }
                var demo=Object.FindObjectOfType<ReportDemoPlayback>();
                using(new EditorGUI.DisabledScope(demo && demo.Busy))
                {
                    if(GUILayout.Button("4. 划沙演示（8 秒后开始）"))Playback().RunTrace();
                    if(GUILayout.Button("5. 落物演示（8 秒后开始）"))Playback().RunDrop();
                    if(GUILayout.Button("重置沙痕与扬沙"))ResetSand();
                }
                if(demo && demo.Countdown>0)EditorGUILayout.HelpBox("请戴好头显："+demo.Countdown+" 秒后开始脚本演示。",MessageType.Info);
            }
            if(natural)
            {
                EditorGUILayout.LabelField("当前版本",natural.enhanced?"增强版":"原版");
                EditorGUILayout.LabelField("沙面位移事件 / 落物冲击",$"{natural.SandEvents} / {natural.ImpactEvents}");
                EditorGUILayout.LabelField("活动细沙粒子 / 声音事件",$"{natural.LiveSilt} / {natural.AudioEvents}");
            }
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("自己操作：右 Grip 移动机械手，R1-D 控制手指；A 开关作业灯。",EditorStyles.wordWrappedLabel);
            using(new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode))
                if(GUILayout.Button("自动检查＋同视角截图（自动进入并退出 Play）"))UnderwaterReportReview.Begin();
            if(GUILayout.Button("打开截图文件夹"))EditorUtility.RevealInFinder(Path.GetFullPath(UnderwaterReportReview.Folder));
            EditorGUILayout.Space();EditorGUILayout.LabelField("佩戴后填写（默认全部未测）",EditorStyles.boldLabel);
            display=EditorGUILayout.Popup("双眼持续刷新、转头稳定",display,judgments);
            trace=EditorGUILayout.Popup("能看清接触后留下的沙痕",trace,judgments);
            silt=EditorGUILayout.Popup("泥沙从接触点出现并漂散",silt,judgments);
            light=EditorGUILayout.Popup("作业区光斑可辨、A 可开关",light,judgments);
            audio=EditorGUILayout.Popup("接触声音实际可听且方位合理",audio,judgments);
            wearerNotes=EditorGUILayout.TextField("操作方式 / 不适 / 改进意见",wearerNotes);
            if(GUILayout.Button("追加保存本次佩戴观察"))
            {
                Directory.CreateDirectory(UnderwaterReportReview.Folder);
                var row=new WearerObservation{localTime=DateTime.Now.ToString("O"),profile=recorder?recorder.researchProfile:"unavailable",
                    enhancedAtSave=natural && natural.enhanced,display=judgments[display],trace=judgments[trace],silt=judgments[silt],light=judgments[light],audio=judgments[audio],notes=wearerNotes};
                File.AppendAllText(UnderwaterReportReview.Folder+"/wearer-observations.jsonl",JsonUtility.ToJson(row)+"\n");
                saveMessage="已追加保存。这是工程验收观察，不是正式临场感问卷。";
            }
            if(saveMessage.Length>0)EditorGUILayout.HelpBox(saveMessage,MessageType.Info);
            EditorGUILayout.EndScrollView();
        }
        [Serializable]class WearerObservation{public string localTime,profile,display,trace,silt,light,audio,notes;public bool enhancedAtSave;}
        static ReportDemoPlayback Playback()
        {
            var demo=Object.FindObjectOfType<ReportDemoPlayback>();return demo?demo:new GameObject("Report demo - explicitly scripted playback").AddComponent<ReportDemoPlayback>();
        }
        public static void Apply(bool enhanced)
        {
            var recorder=Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            if(!Application.isPlaying || !recorder || recorder.Recording)return;
            UnderwaterBaselineValidationWindow.ApplyBaseline(recorder);
            var natural=Object.FindObjectOfType<UnderwaterNaturalPresence>();if(natural)natural.SetEnhanced(enhanced);
            recorder.researchProfile=enhanced?"R06_natural_contact_no_vibration":"R06_previous_version_no_vibration";
        }
        public static void ResetSand()
        {
            foreach(var sand in Object.FindObjectsOfType<UnderwaterDeformableSand>())sand.ResetImpressions();
            Object.FindObjectOfType<UnderwaterInteraction>()?.ClearSediment();Object.FindObjectOfType<UnderwaterNaturalPresence>()?.ClearSilt();
        }
    }

    public sealed class ReportDemoPlayback:MonoBehaviour
    {
        public bool Busy {get;private set;}
        public int Countdown {get;private set;}
        public int StaticRestampEvents {get;private set;}
        public UnderwaterGraspBench Bench()
        {
            var motor=FindObjectOfType<UnderwaterMotor>();
            return FindObjectsOfType<UnderwaterGraspBench>().First(b=>b.task.arm.SeabedArea==motor.InSeabed);
        }
        public void RunTrace(){if(!Busy)StartCoroutine(AfterPreparation(true));}
        public void RunDrop(){if(!Busy)StartCoroutine(AfterPreparation(false));}
        IEnumerator AfterPreparation(bool trace)
        {
            Busy=true;
            for(Countdown=8;Countdown>0;Countdown--)yield return new WaitForSecondsRealtime(1);
            yield return trace?Trace():Drop();
        }
        static void Log(string action)
        {
            Directory.CreateDirectory(UnderwaterReportReview.Folder);
            File.AppendAllText(UnderwaterReportReview.Folder+"/scripted-events.txt",DateTime.Now.ToString("O")+" "+action+" | scripted, not a wearer task\n");
        }
        public IEnumerator Trace()
        {
            Busy=true;Log("standard three-probe sand trajectory");
            var sand=Bench().deformable;sand.Initialize();bool automatic=sand.automaticStamping;sand.automaticStamping=false;
            var probes=new List<GameObject>();var colliders=new List<Collider>();
            var material=new Material(Shader.Find("Universal Render Pipeline/Lit"));material.color=new Color(.28f,.32f,.34f);
            try
            {
                for(int i=0;i<3;i++)
                {
                    var go=GameObject.CreatePrimitive(PrimitiveType.Capsule);go.name="Scripted contact probe "+i;
                    go.transform.SetParent(transform);go.transform.localScale=new Vector3(.024f,.035f,.024f);
                    go.transform.rotation=Quaternion.Euler(90,0,0);go.GetComponent<Renderer>().sharedMaterial=material;
                    go.GetComponent<Collider>().enabled=false;probes.Add(go);colliders.Add(go.GetComponent<Collider>());
                }
                for(int frame=0;frame<32;frame++)
                {
                    float t=frame/31f;
                    for(int i=0;i<3;i++)
                    {
                        // Bounded bench-local geometry, independent of scene world offset.
                        probes[i].transform.position=sand.transform.TransformPoint(new Vector3(-.29f+i*.055f,-.008f,Mathf.Lerp(-.20f,.19f,t)));
                        colliders[i].enabled=true;
                    }
                    Physics.SyncTransforms();sand.Simulate(colliders.ToArray(),1/30f);
                    foreach(var collider in colliders)collider.enabled=false;
                    yield return new WaitForSecondsRealtime(1/30f);
                }
                var natural=FindObjectOfType<UnderwaterNaturalPresence>();int before=natural?natural.SandEvents:0;
                foreach(var collider in colliders)collider.enabled=true;
                Physics.SyncTransforms();sand.Simulate(colliders.ToArray(),.1f);
                StaticRestampEvents=natural?natural.SandEvents-before:0;
                foreach(var collider in colliders)collider.enabled=false;
            }
            finally
            {
                foreach(var go in probes)if(go)Destroy(go);Destroy(material);sand.automaticStamping=automatic;Busy=false;
            }
        }
        public IEnumerator Drop()
        {
            Busy=true;var bench=Bench();var target=bench.task.targets.FirstOrDefault(t=>t && !t.Held && !t.Delivered);
            if(!target){Busy=false;yield break;}
            Log("20 cm free drop: "+target.targetId);
            Vector3 local=new Vector3(.25f,.20f+target.Shape.bounds.extents.y,.17f);
            Vector3 position=bench.deformable.transform.TransformPoint(local);
            target.Body.interpolation=RigidbodyInterpolation.None;target.transform.position=target.Body.position=position;
            target.Body.velocity=target.Body.angularVelocity=Vector3.zero;target.Body.WakeUp();Physics.SyncTransforms();
            Log("Drop start at "+position.ToString("F4")+" kinematic="+target.Body.isKinematic+" gravity="+target.Body.useGravity);
            yield return new WaitForSecondsRealtime(1.6f);Busy=false;
        }
    }

    [InitializeOnLoad]
    public static class UnderwaterReportReview
    {
        internal const string Folder="Logs/PresenceResearch/R06";
        const string Key="Underwater.ReportReview.OwnedPlay";
        static double nextPoll,deadline;
        static UnderwaterReportReview(){EditorApplication.update+=Poll;EditorApplication.playModeStateChanged+=State;}
        static void Poll()
        {
            if(EditorApplication.timeSinceStartup<nextPoll || EditorApplication.isCompiling || EditorApplication.isUpdating)return;
            nextPoll=EditorApplication.timeSinceStartup+.5;
            if(File.Exists(Folder+"/open-demo.request") && !EditorApplication.isPlayingOrWillChangePlaymode)
            {File.Delete(Folder+"/open-demo.request");UnderwaterReportDemo.Open();}
            // A script refresh can invalidate nonserialized scene caches. Never
            // continue an automated review across a domain reload in Play mode.
            if(SessionState.GetBool(Key,false) && EditorApplication.isPlaying && deadline==0)
            {File.WriteAllText(Folder+"/reload-aborted.txt",DateTime.Now.ToString("O"));EditorApplication.isPlaying=false;return;}
            if(!AssetDatabase.LoadAssetAtPath<Material>("Assets/Underwater/Resources/UnderwaterNaturalSilt.mat"))
            {
                var shader=Shader.Find("Underwater/Natural Suspended Silt");
                if(shader)
                {
                    if(!AssetDatabase.IsValidFolder("Assets/Underwater/Resources"))AssetDatabase.CreateFolder("Assets/Underwater","Resources");
                    AssetDatabase.CreateAsset(new Material(shader),"Assets/Underwater/Resources/UnderwaterNaturalSilt.mat");
                }
            }
            if(File.Exists(Folder+"/capture.request") && !EditorApplication.isPlayingOrWillChangePlaymode)
            {File.Delete(Folder+"/capture.request");Begin();}
            if(SessionState.GetBool(Key,false) && EditorApplication.isPlaying && deadline>0 && EditorApplication.timeSinceStartup>deadline)
            {File.WriteAllText(Folder+"/timeout.txt",DateTime.Now.ToString("O"));EditorApplication.isPlaying=false;}
        }
        public static void Begin()
        {
            if(EditorApplication.isPlayingOrWillChangePlaymode || SceneManager.GetActiveScene().name!="UnderwaterRadarSurveyEditable")
            {Debug.LogWarning("Open the underwater editable scene and exit Play before report review.");return;}
            Directory.CreateDirectory(Folder);SessionState.SetBool(Key,true);EditorApplication.isPlaying=true;
        }
        static void State(PlayModeStateChange state)
        {
            if(!SessionState.GetBool(Key,false))return;
            if(state==PlayModeStateChange.EnteredPlayMode)
            {
                deadline=EditorApplication.timeSinceStartup+100;
                new GameObject("Report R06 - disposable automated review").AddComponent<ReportReviewCapture>();
            }
            if(state==PlayModeStateChange.EnteredEditMode){SessionState.EraseBool(Key);deadline=0;}
        }
    }

    public sealed class ReportReviewCapture:MonoBehaviour
    {
        const string Folder=UnderwaterReportReview.Folder;
        readonly List<string> checks=new List<string>(),errors=new List<string>();
        readonly List<float> frameTimes=new List<float>();
        Camera observer;RenderTexture target;
        bool measure;
        void Update(){if(measure)frameTimes.Add(Time.unscaledDeltaTime*1000);}
        void Check(bool condition,string label){(condition?checks:errors).Add(label);}
        void OnLog(string message,string stack,LogType type){if(type==LogType.Exception || type==LogType.Error)errors.Add(message);}
        IEnumerator Start()
        {
            Application.logMessageReceived+=OnLog;
            yield return new WaitForSecondsRealtime(3);
            var motor=FindObjectOfType<UnderwaterMotor>();if(!motor.InSeabed)motor.SwitchArea();
            yield return new WaitForSecondsRealtime(1);
            var natural=FindObjectOfType<UnderwaterNaturalPresence>();
            var playback=gameObject.AddComponent<ReportDemoPlayback>();var bench=playback.Bench();var sand=bench.deformable;
            var recorder=FindObjectOfType<UnderwaterPresenceExperiment>();
            var shader=Shader.Find("Underwater/Natural Suspended Silt");
            Check(shader && !ShaderUtil.ShaderHasError(shader),"Silt shader compiles for the active graphics API");
            Check(Resources.Load<Material>("UnderwaterNaturalSilt"),"Resource material references shader for player builds");
            Check(FindObjectsOfType<UnderwaterNaturalPresence>().Length==1,"One natural-contact manager per scene");
            var go=new GameObject("Report - offscreen observer");go.transform.SetParent(transform);observer=go.AddComponent<Camera>();observer.CopyFrom(motor.origin.Camera);
            observer.enabled=false;observer.stereoTargetEye=StereoTargetEyeMask.None;observer.cullingMask&=~(1<<5);observer.nearClipPlane=.015f;
            observer.GetUniversalAdditionalCameraData().allowXRRendering=false;
            target=new RenderTexture(1600,1000,24,RenderTextureFormat.ARGB32);target.Create();observer.targetTexture=target;
            Vector3 center=sand.transform.position;
            Vector3 close=center+new Vector3(.78f,.56f,-.75f);
            Vector3 look=center+new Vector3(-.03f,.08f,0);
            UnderwaterReportDemo.Apply(false);UnderwaterReportDemo.ResetSand();yield return null;
            Shot("01-original-workbench",close,look,46);
            int oldEvents=natural.SandEvents;
            yield return playback.Trace();yield return null;
            Check(natural.SandEvents==oldEvents && natural.LiveSilt==0,"Original condition emits no NEW contact silt");
            Shot("02-original-trace",close,look,46);
            UnderwaterReportDemo.ResetSand();UnderwaterReportDemo.Apply(true);yield return null;
            Check(FindObjectsOfType<Wa100SurfaceContact>().All(c=>!c.HapticsEnabled) && FindObjectsOfType<UnderwaterSensoryHydrodynamics>().All(m=>!m.controllerFlowFeedback),"Enhanced report condition disables both kinds of controller vibration");
            Check(!recorder.showContactMarker && !recorder.playContactSound,"No abstract contact marker or synthetic alert cue");
            measure=true;Shot("03-enhanced-workbench",close,look,46);
            var trajectory=playback.Trace();
            for(int i=0;trajectory.MoveNext();i++)
            {
                yield return trajectory.Current;
                if(i%2==0)Shot("trace-"+(i/2).ToString("D2"),close,look,46);
                if(i==16)Shot("04-enhanced-during-trace",close,look,46);
            }
            Check(natural.SandEvents>oldEvents && natural.TotalDisplacedVolume>0,"Actual heightfield displacement drives silt emission");
            Check(sand.DeepestDent>.008f && sand.ActiveSamples>0,"Contact trace persists as local sand geometry");
            Check(natural.LiveSilt>0 && natural.LiveSilt<=384,"Visible world-space silt remains within its 384 particle budget");
            Check(natural.FocusActive,"Task light follows active work area");
            Check(playback.StaticRestampEvents==0,"Static re-stamping after sand relaxation emits no false excavation event");
            yield return null;
            Shot("05-enhanced-trace",close,look,46);
            yield return new WaitForSecondsRealtime(.7f);Shot("06-trace-drift",close,look,46);
            int impacts=natural.ImpactEvents;
            var drop=playback.Drop();
            while(drop.MoveNext())
            {
                // Capture the first second densely for a genuine rendered motion clip.
                for(int i=0;i<24;i++){yield return new WaitForSecondsRealtime(1/24f);Shot("drop-"+i.ToString("D2"),close,look,46);}
            }
            Check(natural.ImpactEvents>impacts,"Free object collision generates an impact event");
            foreach(var relay in FindObjectsOfType<UnderwaterNaturalImpact>())
                File.AppendAllText(Folder+"/scripted-events.txt",relay.name+" last surface="+relay.LastSurface+" speed="+relay.LastSpeed+" normalY="+relay.LastNormalY+"\n");
            Shot("07-impact",close,look,46);
            measure=false;
            yield return new WaitForSecondsRealtime(5);
            Check(natural.LiveSilt<384,"Transient silt clears instead of accumulating indefinitely");
            Shot("08-recovery",close,look,46);
            var rov=FindObjectsOfType<UnderwaterRovMovement>().First(r=>r.seabed);
            Vector3 hull=rov.transform.TransformPoint(rov.collisionCentre);Vector3 overview=Vector3.Lerp(hull,center,.45f);
            Shot("09-system",overview+new Vector3(3.2f,1.35f,-3.1f),overview,49);
            Check(UnderwaterBaselineValidationWindow.ApplyBaseline(recorder) && !natural.enhanced,"P0 baseline explicitly switches this enhancement off");
            recorder.participantCode="software_check";recorder.taskCode="R06_conditions_regression";recorder.BeginTrial();
            string condition=File.ReadAllText(Path.Combine(recorder.OutputDirectory,"conditions.json"));
            Check(condition.Contains("\"naturalContactEnabled\": false"),"Trial conditions serialize natural-contact state");recorder.EndTrial();
            frameTimes.Sort();
            File.WriteAllText(Folder+"/review.json",JsonUtility.ToJson(new Report{
                localTime=DateTime.Now.ToString("O"),passed=errors.Count==0,checks=checks.ToArray(),errors=errors.ToArray(),
                scope="Real Unity Play, standardized scripted probes and physical free drop; not a wearer study or HMD performance measurement.",
                sandEvents=natural.SandEvents,impacts=natural.ImpactEvents,siltEmitted=natural.EmittedSilt,audioEvents=natural.AudioEvents,
                maxDent=sand.DeepestDent,displacedM3=natural.TotalDisplacedVolume,
                captureAffectedEditorP95Ms=frameTimes.Count==0?0:frameTimes[Mathf.Clamp((int)(frameTimes.Count*.95f),0,frameTimes.Count-1)]},true));
            File.WriteAllText(Folder+"/complete.txt",DateTime.Now.ToString("O"));
            Application.logMessageReceived-=OnLog;EditorApplication.isPlaying=false;
        }
        void Shot(string name,Vector3 position,Vector3 look,float fov)
        {
            observer.transform.SetPositionAndRotation(position,Quaternion.LookRotation(look-position));observer.fieldOfView=fov;
            var old=RenderTexture.active;var pixels=new Texture2D(target.width,target.height,TextureFormat.RGB24,false);
            try
            {
                RenderPipeline.SubmitRenderRequest(observer,new UniversalRenderPipeline.SingleCameraRequest{destination=target});
                RenderTexture.active=target;pixels.ReadPixels(new Rect(0,0,target.width,target.height),0,0);pixels.Apply();
                File.WriteAllBytes(Folder+"/"+name+".png",pixels.EncodeToPNG());
            }
            finally{RenderTexture.active=old;Destroy(pixels);}
        }
        void OnDestroy(){Application.logMessageReceived-=OnLog;if(observer)observer.targetTexture=null;if(target){target.Release();Destroy(target);}}
        [Serializable]class Report
        {
            public string localTime,scope;public bool passed;public string[] checks,errors;
            public int sandEvents,impacts,siltEmitted,audioEvents;public float maxDent,displacedM3,captureAffectedEditorP95Ms;
        }
    }
}
