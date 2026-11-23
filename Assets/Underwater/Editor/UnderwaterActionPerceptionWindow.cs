using System.Collections;
using System.Collections.Generic;
using System.Linq;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using System;
using System.IO;
using UnityEditor;
using UnityEngine;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public sealed class UnderwaterActionPerceptionWindow:EditorWindow
    {
        Vector2 scroll;
        string participant="self",note="",message="",lastTrial="";
        bool discomfortMeasured,showScoringGuide=true;
        bool trialAudible;
        int condition,agency,naturalness,noticed,discomfort;
        readonly string[] conditions={"A0 同步闭环（主条件）","A1 仅接触声音增加 150 ms 延迟","A2 仅接触声音增益 60%","H1 仅振动增加 150 ms（需手动启用）"};
        readonly string[] judgments={"未测","未察觉","察觉到失配"};
        [MenuItem("Tools/Underwater/Presence Research/Part 1 动作—感知闭环")]
        public static void Open(){var w=GetWindow<UnderwaterActionPerceptionWindow>("Part 1 闭环");w.minSize=new Vector2(590,650);}
        void OnInspectorUpdate(){Repaint();}
        void OnGUI()
        {
            scroll=EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.HelpBox("主条件使用视觉和空间声音。振动需要手动启用；R1-D 不输出力反馈。座椅姿态目前仅导出参考信号。",MessageType.Info);
            var loop=Object.FindObjectOfType<UnderwaterActionPerceptionLoop>();var recorder=Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            var sound=Object.FindObjectOfType<UnderwaterSoundscape>();var natural=Object.FindObjectOfType<UnderwaterNaturalPresence>();
            bool recording=recorder && recorder.Recording;
            EditorGUILayout.LabelField("开始前先确认你实际听见声音",EditorStyles.boldLabel);
            using(new EditorGUI.DisabledScope(!Application.isPlaying || recording || !sound || !natural))
            {
                if(GUILayout.Button("修复电脑输出到 PICO 扬声器"))
                {
                    var start=new System.Diagnostics.ProcessStartInfo("powershell.exe","-NoProfile -ExecutionPolicy Bypass -File \""+Path.GetFullPath("Tools/Set-UnderwaterAudioRoute.ps1")+"\" -Action Pico")
                    {UseShellExecute=false,CreateNoWindow=true,WindowStyle=System.Diagnostics.ProcessWindowStyle.Hidden};System.Diagnostics.Process.Start(start);sound.ConfirmAudible(false);
                }
                if(GUILayout.Button("试听输出：左右／双侧测试声（戴着头显也可按右扳机）"))sound.TestSound();
                if(GUILayout.Button("试听接触声音（8 秒准备＋3 秒播放）"))
                {sound.ConfirmAudible(false);sound.muted=false;natural.SetEnhanced(true);natural.contactAudio=true;var eye=Object.FindObjectOfType<UnderwaterMotor>().origin.Camera.transform;natural.PreviewContactAudio(eye.position,eye.forward);}
                if(natural)natural.contactAudioCalibrationGain=EditorGUILayout.Slider("接触声校准音量（各条件相同）",natural.contactAudioCalibrationGain,.1f,2);
                using(new EditorGUI.DisabledScope(natural && natural.AudioCalibrating))
                    if(GUILayout.Button("我已经听见测试声和接触声"))sound.ConfirmAudible(true);
                if(GUILayout.Button("仍然听不见（声音项记为未测）"))sound.ConfirmAudible(false);
            }
            bool audible=sound && sound.wearerConfirmedAudible && !sound.muted && AudioListener.volume>.01f;
            EditorGUILayout.HelpBox(audible?"本人已确认可听。可以比较 A0/A1/A2。":"声音尚未通过本人确认，先不开始声音条件比较；没有声音不等于没有察觉延迟。",audible?MessageType.Info:MessageType.Warning);
            if(natural)EditorGUILayout.LabelField("接触声 DSP 峰值（不代表已到耳）",natural.SharedAudioPeak.ToString("F4"));
            var mechanical=Object.FindObjectOfType<UnderwaterMotionAudio>();
            if(mechanical)
            {
                EditorGUILayout.LabelField("独立机械声音 / 持续水声",EditorStyles.boldLabel);
                using(new EditorGUI.DisabledScope(recording))
                {mechanical.armVolume=EditorGUILayout.Slider("机械臂音量（较轻）",mechanical.armVolume,0,.5f);mechanical.fingerVolume=EditorGUILayout.Slider("手指音量（较明显）",mechanical.fingerVolume,0,.6f);}
                EditorGUILayout.LabelField("实际关节运动速度",$"手臂 {mechanical.ArmSpeed:F1}°/s；手指 {mechanical.FingerSpeed:F1}°/s");
                EditorGUILayout.LabelField("输出电平 / 水声",$"臂 {mechanical.ArmLevel:F3}；指 {mechanical.FingerLevel:F3}；水声 {(mechanical.WaterPlaying?"持续播放":"未播放")}");
                if(natural)EditorGUILayout.LabelField("接触负载声强度（虚拟估计）",natural.SharedLoadDrive.ToString("F3"));
                EditorGUILayout.HelpBox("机械声随实际关节运动起落；压沙、碰撞或抓紧目标另叠加负载声。A1/A2 只改变接触声，水声与机械声保持一致。压住不动仍有负载声属于预期；离开接触后仍明显发声才需记录。",MessageType.Info);
            }
            using(new EditorGUI.DisabledScope(!Application.isPlaying || !loop || recording))
            {
                participant=EditorGUILayout.TextField("参与者代号",participant);
                condition=EditorGUILayout.Popup("条件",condition,conditions);
                if(GUILayout.Button("1. 应用所选条件",GUILayout.Height(32)))
                {
                    Apply(condition,recorder,loop);message="已应用 "+conditions[condition]+"。再开始记录。";
                }
                if(loop)
                {
                    loop.hapticEnabled=EditorGUILayout.Toggle("接触振动（PICO 右手柄）",loop.hapticEnabled);
                    loop.bodyVibrationEnabled=EditorGUILayout.Toggle("ROV 加速度振动编码",loop.bodyVibrationEnabled);
                    EditorGUILayout.LabelField("左/右用对应手柄；前/后用双侧长短脉冲。它是感觉替代，不能施加方向力。",EditorStyles.wordWrappedLabel);
                }
            }
            using(new EditorGUI.DisabledScope(!Application.isPlaying || !loop || !loop.loopEnabled || !recorder || recording || !audible || (natural && natural.AudioCalibrating) || (condition==3 && !loop.hapticEnabled)))
                if(GUILayout.Button("2. 开始本次记录",GUILayout.Height(30)))
                {
                    bool contactHaptic=loop.hapticEnabled,bodyHaptic=loop.bodyVibrationEnabled;
                    Apply(condition,recorder,loop);loop.hapticEnabled=contactHaptic;loop.bodyVibrationEnabled=bodyHaptic;
                    recorder.participantCode=participant;recorder.taskCode="Part1_press_slide_grasp";recorder.BeginTrial();lastTrial=recorder.OutputDirectory;trialAudible=audible;
                    agency=naturalness=noticed=discomfort=0;discomfortMeasured=false;message=recorder.Status;
                }
            using(new EditorGUI.DisabledScope(!recording))
            {
                if(GUILayout.Button("我现在察觉到反馈失配（记录时刻）"))loop.ReportPerceivedMismatch("wearer_or_observer_button; "+note);
                if(GUILayout.Button("3. 结束本次记录")){recorder.EndTrial();message=recorder.Status;}
            }
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("动作：轻压 → 加快下压 → 停住 → 抽出 → 握住并放开目标。",EditorStyles.wordWrappedLabel);
            using(new EditorGUI.DisabledScope(!Application.isPlaying || !loop))
            {
                if(GUILayout.Button("前往海底沙台观察位"))
                {
                    var motor=Object.FindObjectOfType<UnderwaterMotor>();if(!motor.InSeabed)motor.SwitchArea();
                    var bench=Playback().Bench();Vector3 center=bench.deformable.transform.position;
                    motor.origin.MoveCameraToWorldLocation(center+new Vector3(.6f,.85f,-.95f));
                    motor.origin.MatchOriginUpCameraForward(Vector3.up,Vector3.ProjectOnPlane(center-motor.origin.Camera.transform.position,Vector3.up).normalized);
                    var body=motor.GetComponent<Rigidbody>();body.position=motor.transform.position;body.rotation=motor.transform.rotation;body.velocity=Vector3.zero;Physics.SyncTransforms();
                }
                var playback=Object.FindObjectOfType<ReportDemoPlayback>();
                using(new EditorGUI.DisabledScope(playback && playback.Busy))
                {
                    if(GUILayout.Button("标准划沙演示（8 秒后开始，脚本回放）"))Playback().RunTrace();
                    if(GUILayout.Button("重置沙面与扬沙"))UnderwaterReportDemo.ResetSand();
                }
                if(playback && playback.Countdown>0)EditorGUILayout.HelpBox("请戴好头显："+playback.Countdown+" 秒后开始。",MessageType.Info);
            }
            if(loop)
            {
                var frame=loop.Current;EditorGUILayout.LabelField(loop.Status,EditorStyles.wordWrappedLabel);
                EditorGUILayout.LabelField("共享编号 / 来源",frame.sequence+" / "+frame.source);
                EditorGUILayout.LabelField("阻力 / 变化率（虚拟估计）",$"{frame.forceProxyN:F2} N / {frame.forceRateNPerS:F2} N/s");
                EditorGUILayout.LabelField("功率 / 累积功（虚拟估计）",$"{frame.powerProxyW:F3} W / {frame.workProxyJ:F3} J");
                EditorGUILayout.LabelField("共享强度 / 脉冲密度",$"{frame.drive:F2} / {frame.pulseRateHz:F1} Hz");
                EditorGUILayout.LabelField("ROV 加速度编码",loop.BodyCue.direction+" | "+loop.BodyCue.accelerationLocal.ToString("F2"));
                EditorGUILayout.LabelField("待调度 / 时序修复",loop.PendingCount+" / "+loop.TimingRepairs);
            }
            EditorGUILayout.Space();EditorGUILayout.LabelField("本轮主观观察（结束后填写）",EditorStyles.boldLabel);
            using(new EditorGUI.DisabledScope(!trialAudible))noticed=EditorGUILayout.Popup("声音是否与动作失配",noticed,judgments);
            agency=EditorGUILayout.IntSlider("我能控制反馈：0 未测，1–7",agency,0,7);
            naturalness=EditorGUILayout.IntSlider("反馈自然：0 未测，1–7",naturalness,0,7);
            discomfortMeasured=EditorGUILayout.Toggle("已评价不适程度",discomfortMeasured);
            if(discomfortMeasured)discomfort=EditorGUILayout.IntSlider("不适：0 无，10 最严重",discomfort,0,10);
            showScoringGuide=EditorGUILayout.Foldout(showScoringGuide,"具体看什么、如何打分");
            if(showScoringGuide)
            {
                EditorGUILayout.HelpBox("反馈观察：轻压、快压、停两秒、抽出各做三次。看扬沙位置和强弱、听摩擦声强弱及停止时间；听不见声音就记未测。",MessageType.Info);
                EditorGUILayout.LabelField("失配：离开接触后负载声仍明显持续、停止运动后机械声仍拖尾、声音明显跟不上动作，或相同动作强弱关系不一致。压住不动时的持续负载声、水声属于预期。A2 仅变轻不自动等于时间失配。",EditorStyles.wordWrappedLabel);
                EditorGUILayout.LabelField("控制感：我能通过动作可靠开始、加强、停止反馈；张手能放开，停手不会自己动。1 经常失控；4 大致可控但需反复修正；7 几乎每次都按意图响应。",EditorStyles.wordWrappedLabel);
                EditorGUILayout.LabelField("自然程度：手指根部连在掌上，绕机械轴稳定转动；无飘动、弹跳、穿透；泥沙从接触处扬起，声音位置合理。1 明显违和；4 部分自然但常有破绽；7 连续一致、很少违和。2/3/5/6 选相邻程度。",EditorStyles.wordWrappedLabel);
            }
            note=EditorGUILayout.TextField("动作方式 / 异常 / 是否本人佩戴",note);
            using(new EditorGUI.DisabledScope(string.IsNullOrEmpty(lastTrial)))
                if(GUILayout.Button("4. 追加保存本轮观察"))
                {
                    File.AppendAllText(Path.Combine(lastTrial,"part1-observations.jsonl"),JsonUtility.ToJson(new Observation{
                        localTime=DateTime.Now.ToString("O"),notice=trialAudible?judgments[noticed]:"未测",agency=agency,naturalness=naturalness,discomfort=discomfortMeasured?discomfort:-1,note=note,
                        audioConfirmed=trialAudible,ratingScope=trialAudible?"visual_audio":"visual_only_audio_unmeasured"})+"\n");
                    message="已追加。上述评分是工程观察，正式能动感/临场感量表另行确定。";
                }
            if(!string.IsNullOrEmpty(lastTrial) && GUILayout.Button("打开本次数据文件夹"))EditorUtility.RevealInFinder(lastTrial);
            if(!string.IsNullOrEmpty(message))EditorGUILayout.HelpBox(message,MessageType.Info);
            EditorGUILayout.EndScrollView();
        }
        public static void Apply(int condition,UnderwaterPresenceExperiment recorder,UnderwaterActionPerceptionLoop loop)
        {
            if(!Application.isPlaying || !recorder || recorder.Recording || !loop)return;
            UnderwaterBaselineValidationWindow.ApplyBaseline(recorder);
            var natural=Object.FindObjectOfType<UnderwaterNaturalPresence>();if(natural){natural.SetEnhanced(true);natural.contactAudio=true;}
            loop.audioDelayMs=condition==1?150:0;loop.hapticDelayMs=condition==3?150:0;
            loop.audioGain=condition==2?.6f:1;loop.hapticGain=1;
            loop.hapticEnabled=false;loop.bodyVibrationEnabled=false;loop.SetLoopEnabled(true);
            recorder.researchProfile="Part1_"+new[]{"A0_sync","A1_audio150","A2_audio_gain060","H1_haptic150"}[Mathf.Clamp(condition,0,3)];
            recorder.delayCondition=condition==1?"audio_request_150ms":condition==3?"haptic_request_150ms":"native_no_injection";
        }
        static ReportDemoPlayback Playback()
        {var p=Object.FindObjectOfType<ReportDemoPlayback>();return p?p:new GameObject("Part1 explicitly scripted demonstration").AddComponent<ReportDemoPlayback>();}
        [Serializable]class Observation{public string localTime,notice,note,ratingScope;public int agency,naturalness,discomfort;public bool audioConfirmed;}
    }

    [InitializeOnLoad]
    public static class UnderwaterActionPerceptionChecks
    {
        internal const string Folder="Logs/ActionPerception/Review";
        const string Key="Underwater.Part1.OwnedPlay";
        static double poll,deadline;
        static UnderwaterActionPerceptionChecks(){EditorApplication.update+=Update;EditorApplication.playModeStateChanged+=State;}
        [MenuItem("Tools/Underwater/Presence Research/Part 1 自动验收")]
        public static void Run()
        {
            if(EditorApplication.isPlayingOrWillChangePlaymode || UnityEngine.SceneManagement.SceneManager.GetActiveScene().name!="UnderwaterRadarSurveyEditable")return;
            Directory.CreateDirectory(Folder);SessionState.SetBool(Key,true);EditorApplication.isPlaying=true;
        }
        static void Update()
        {
            if(EditorApplication.timeSinceStartup<poll || EditorApplication.isCompiling || EditorApplication.isUpdating)return;poll=EditorApplication.timeSinceStartup+.3;
            if(File.Exists(Folder+"/open.request") && !EditorApplication.isPlayingOrWillChangePlaymode){File.Delete(Folder+"/open.request");UnderwaterActionPerceptionWindow.Open();}
            if(File.Exists(Folder+"/check.request") && !EditorApplication.isPlayingOrWillChangePlaymode){File.Delete(Folder+"/check.request");Run();}
            if(SessionState.GetBool(Key,false) && EditorApplication.isPlaying && (deadline==0 || EditorApplication.timeSinceStartup>deadline))
            {File.WriteAllText(Folder+"/aborted.txt","Reload or timeout "+DateTime.Now.ToString("O"));EditorApplication.isPlaying=false;}
        }
        static void State(PlayModeStateChange state)
        {
            if(!SessionState.GetBool(Key,false))return;
            if(state==PlayModeStateChange.EnteredPlayMode){deadline=EditorApplication.timeSinceStartup+90;new GameObject("Part 1 - engineering regression fixture").AddComponent<ActionPerceptionProbe>();}
            if(state==PlayModeStateChange.EnteredEditMode){SessionState.EraseBool(Key);deadline=0;}
        }
    }
}

namespace UnderwaterBaseline.Editor
{
    public sealed class ActionPerceptionProbe:MonoBehaviour
    {
        const string Folder=UnderwaterActionPerceptionChecks.Folder;
        readonly List<string> checks=new List<string>(),errors=new List<string>(),trials=new List<string>();
        readonly List<Delivery> issued=new List<Delivery>();
        [Serializable]class Delivery{public long sequence;public string channel,stage,source;public double sourceAt,dueAt,issuedAt;public float drive,gain,appliedAudio;}
        void Check(bool condition,string label){(condition?checks:errors).Add(label);}
        void Log(string message,string stack,LogType type){if(type==LogType.Error || type==LogType.Exception)errors.Add(message);}
        void MathChecks()
        {
            ActionContactObservation Input(float force,float power,float depth=.02f,float area=.002f)=>new ActionContactObservation{
                source="numerical_fixture",producedAt=0,dt=.05f,contact=true,forceN=force,powerW=power,depthM=depth,areaM2=area};
            var slow=new ActionFeedbackModel();var fast=new ActionFeedbackModel();ActionFeedbackFrame a=default,b=default;
            for(int i=0;i<60;i++){a=slow.Evaluate(Input(8,.2f),i);b=fast.Evaluate(Input(8,2),i);}
            Check(b.drive>a.drive && b.pulseRateHz>a.pulseRateHz,"Higher interaction power increases the shared drive and pulse density");
            Check(b.workProxyJ>a.workProxyJ,"Interaction work integrates positive power over time");
            var amplitudeModel=new ActionFeedbackModel();a=amplitudeModel.Evaluate(Input(8,1,.005f,.0005f),0);b=amplitudeModel.Evaluate(Input(8,1,.03f,.003f),1);
            Check(b.amplitude>a.amplitude && b.amplitude<=.22f,"Depth and area increase bounded haptic amplitude");
            var staticModel=new ActionFeedbackModel();for(int i=0;i<100;i++)a=staticModel.Evaluate(Input(8,0),i);
            Check(a.drive<.001f && Mathf.Abs(a.forceRateNPerS)<.01f,"A stationary constant load decays to no artificial changing-resistance cue");
            b=staticModel.Evaluate(Input(18,.4f),101);Check(b.forceRateNPerS>0 && b.drive>a.drive,"Increasing resistance produces a positive gradient and stronger response");
            a=staticModel.Evaluate(new ActionContactObservation{dt=.05f,contact=false},102);Check(a.drive==0 && a.amplitude==0 && a.pulseRateHz==0,"Leaving contact ends new feedback generation");
            a=staticModel.Evaluate(Input(float.NaN,float.PositiveInfinity,float.NaN,float.NaN),103);
            Check(float.IsFinite(a.forceProxyN) && float.IsFinite(a.drive) && float.IsFinite(a.depthM),"Nonfinite proxy inputs are bounded without invalid output scalars");
            var queue=new ActionFeedbackScheduler();var frame=new ActionFeedbackFrame{sequence=7,producedAt=10};var delivered=new List<ActionFeedbackDelivery>();int missed=0;
            queue.Enqueue(frame,ActionFeedbackChannel.Visual,0,1);queue.Enqueue(frame,ActionFeedbackChannel.Audio,.15,.6f);queue.Enqueue(frame,ActionFeedbackChannel.Haptic,.2,1.4f);
            queue.Pump(10,.1,(d,t)=>delivered.Add(d),(d,t)=>missed++);
            Check(delivered.Count==1 && delivered[0].channel==ActionFeedbackChannel.Visual,"Visual delivery stays immediate while other channels wait");
            queue.Pump(10.15,.1,(d,t)=>delivered.Add(d),(d,t)=>missed++);queue.Pump(10.2,.1,(d,t)=>delivered.Add(d),(d,t)=>missed++);
            Check(delivered.Count==3 && delivered.All(d=>d.frame.sequence==7 && d.frame.producedAt==10),"All channels preserve one sequence ID and source timestamp");
            Check(missed==0 && Math.Abs(delivered[1].dueAt-10.15)<1e-8 && Mathf.Abs(delivered[1].gain-.6f)<1e-6f,"Requested delay and gain are preserved rather than auto-corrected away");
            queue.Enqueue(frame,ActionFeedbackChannel.Audio,0,1);queue.Pump(10.4,.1,(d,t)=>delivered.Add(d),(d,t)=>missed++);
            Check(missed==1 && queue.Count==0,"Unexpected scheduler lateness is dropped and reported");
            bool capacity=true;for(int i=0;i<256;i++)capacity&=queue.Enqueue(frame,ActionFeedbackChannel.Audio,.5,1);
            Check(capacity && !queue.Enqueue(frame,ActionFeedbackChannel.Audio,.5,1),"Pending feedback has a strict 256 item bound");queue.Clear();Check(queue.Count==0,"Resynchronization removes pending mismatched feedback");
            var body=UnderwaterActionPerceptionLoop.MapBodyCue(Vector3.zero,Quaternion.identity,1);
            Check(body.direction=="steady" && body.strength==0,"Steady vehicle exports zero acceleration cue");
            var axes=Quaternion.Euler(0,90,0);body=UnderwaterActionPerceptionLoop.MapBodyCue(axes*Vector3.right,axes,2);
            Check(body.direction=="right" && body.accelerationLocal.x>.9f,"Acceleration direction follows the vehicle's local frame");
            body=UnderwaterActionPerceptionLoop.MapBodyCue(new Vector3(-100,0,100),Quaternion.identity,3);
            Check(body.accelerationLocal.magnitude<=2.001f && Mathf.Abs(body.proposedPitchDegrees)<=2 && Mathf.Abs(body.proposedRollDegrees)<=2,"Exported seat reference is bounded; it does not actuate hardware");
        }
        IEnumerator Start()
        {
            Directory.CreateDirectory(Folder);Application.logMessageReceived+=Log;MathChecks();yield return new WaitForSecondsRealtime(2);
            var loop=FindObjectOfType<UnderwaterActionPerceptionLoop>();var natural=FindObjectOfType<UnderwaterNaturalPresence>();
            var recorder=FindObjectOfType<UnderwaterPresenceExperiment>();var motor=FindObjectOfType<UnderwaterMotor>();
            Check(loop && FindObjectsOfType<UnderwaterActionPerceptionLoop>().Length==1,"Exactly one shared-loop owner installed");
            if(!loop || !natural || !recorder || !motor){Finish();yield break;}
            if(!motor.InSeabed)motor.SwitchArea();
            var audio=FindObjectOfType<UnderwaterSoundscape>();if(audio)audio.muted=false;
            yield return null;
            var playback=gameObject.AddComponent<ReportDemoPlayback>();var bench=playback.Bench();
            UnderwaterBaselineValidationWindow.ApplyBaseline(recorder);
            Check(!loop.loopEnabled && !UnderwaterActionPerceptionLoop.OwnsFeedback,"P0 baseline disables shared-loop ownership");
            UnderwaterActionPerceptionWindow.Apply(0,recorder,loop);yield return null;
            var haptics=bench.task.arm.Contact.Haptics;bool originalFlag=bench.task.arm.Contact.HapticsEnabled;
            bench.task.arm.Contact.HapticsEnabled=true;int before=haptics.PulseRequests;haptics.RequestPulse();bench.task.arm.Contact.Pulse();bench.task.arm.Contact.HapticsEnabled=originalFlag;
            Check(haptics.PulseRequests==before,"Legacy collision pulses yield to shared-loop ownership");
            loop.Issued+=(d,t)=>issued.Add(new Delivery{sequence=d.frame.sequence,sourceAt=d.frame.producedAt,dueAt=d.dueAt,issuedAt=t,
                channel=d.channel.ToString(),stage=d.frame.stage,source=d.frame.source,drive=d.frame.drive,gain=d.gain,appliedAudio=natural.SharedAudioDrive});
            for(int condition=0;condition<3;condition++)
            {
                UnderwaterActionPerceptionWindow.Apply(condition,recorder,loop);UnderwaterReportDemo.ResetSand();yield return null;
                issued.Clear();int grains=natural.EmittedSilt;
                recorder.participantCode="software_fixture";recorder.taskCode="Part1_standard_geometry_C"+condition;recorder.BeginTrial();trials.Add(recorder.OutputDirectory);
                yield return playback.Trace();yield return new WaitForSecondsRealtime(.6f);recorder.EndTrial();
                Check(natural.EmittedSilt>grains,"C"+condition+": actual standard geometry drives continuous local silt");
                var groups=issued.Where(d=>d.stage=="sand" && d.source=="scripted_geometry" && d.drive>.02f).GroupBy(d=>d.sequence).Where(g=>g.Select(d=>d.channel).Distinct().Count()==3).ToArray();
                Check(groups.Length>0,"C"+condition+": one physical sample reaches all three channel schedulers");
                Check(groups.All(g=>g.Select(d=>d.sourceAt).Distinct().Count()==1),"C"+condition+": common source timestamps remain identical");
                var sound=issued.Where(d=>d.channel=="Audio" && d.stage=="sand" && d.drive>.02f).ToArray();
                double delay=condition==1?.15:0;float gain=condition==2?.6f:1;
                Check(sound.Length>0 && sound.All(d=>Math.Abs(d.dueAt-d.sourceAt-delay)<.00001),"C"+condition+": sound due time matches the configured delay");
                Check(sound.All(d=>Math.Abs(d.appliedAudio-Mathf.Clamp01(d.drive*gain))<.0001f),"C"+condition+": continuous audio readback follows the same drive and configured gain");
                string linked=Path.Combine(recorder.OutputDirectory,"action-loop");
                Check(new[]{"shared-samples.jsonl","channel-deliveries.jsonl","events.jsonl","conditions.json"}.All(f=>File.Exists(Path.Combine(linked,f))),"C"+condition+": linked trial contains shared samples, deliveries, conditions and events");
                var recorded=JsonUtility.FromJson<Recorded>(File.ReadAllText(Path.Combine(recorder.OutputDirectory,"conditions.json")));
                Check(recorded.actionPerception!=null && recorded.actionPerception.enabled && Math.Abs(recorded.actionPerception.audioDelayMs-delay*1000)<.01 && Mathf.Abs(recorded.actionPerception.audioGain-gain)<.0001f,
                    "C"+condition+": parent trial serializes the actual loop condition");
            }
            Check(loop.HapticRequests==0 && !loop.bodyVibrationEnabled,"Engineering fixtures send no physical vibration requests");
            var compliance=FindObjectOfType<UnderwaterGraspVisualCompliance>();var item=bench.task.targets.First(t=>t && t.Shape);
            Vector3 position=item.Body.position,size=item.Shape.size;var originals=item.GetComponentsInChildren<MeshFilter>().Select(f=>f.sharedMesh).ToArray();
            compliance.Apply(item,1);
            Check(compliance.MaximumWorldDisplacement<=.00101f,"Soft-target visual deformation stays within one millimetre");
            Check(compliance.MaximumWorldDisplacement>0,"Actual target mesh supports the bounded grasp visual cue");
            Check(item.Body.position==position && item.Shape.size==size,"Visual grasp cue preserves target pose and collision size");compliance.Restore();yield return null;
            Check(item.GetComponentsInChildren<MeshFilter>().Select(f=>f.sharedMesh).SequenceEqual(originals),"Disabling grasp cue restores original shared meshes");
            var rov=FindObjectsOfType<UnderwaterRovMovement>().First(r=>r.seabed);Vector3 eye=motor.origin.Camera.transform.position;
            float acceleration=0;void BodySample(RovBodyCue cue){acceleration=Mathf.Max(acceleration,cue.strength);}
            loop.BodyCueReady+=BodySample;
            for(int i=0;i<12;i++){rov.Move(new Vector2(.5f,0),.02f);yield return new WaitForSecondsRealtime(.025f);}
            loop.BodyCueReady-=BodySample;
            Check(acceleration>0 || rov.Blocked,"Vehicle movement exports acceleration, or remains blocked by its original guards");
            Check(Vector3.Distance(eye,motor.origin.Camera.transform.position)<.06f,"ROV acceleration cues do not translate the XR observer");
            UnderwaterActionPerceptionWindow.Apply(0,recorder,loop);UnderwaterReportDemo.ResetSand();yield return null;
            int impactBefore=natural.ImpactEvents,audioBefore=natural.AudioEvents;
            yield return playback.Drop();
            Check(natural.ImpactEvents>impactBefore && natural.AudioEvents>audioBefore,"Natural free-drop impact visuals and sound remain available under loop ownership");
            // Real scene screenshot of the shared visual output, outside trial timing data.
            var trace=playback.Trace();int step=0;
            while(trace.MoveNext()){yield return trace.Current;if(step++==18)Capture(bench);}
            UnderwaterBaselineValidationWindow.ApplyBaseline(recorder);yield return null;
            Check(!loop.loopEnabled && loop.PendingCount==0 && natural.SharedAudioDrive==0,"Leaving the loop clears pending outputs and continuous sound");
            Finish();
        }
        void Capture(UnderwaterGraspBench bench)
        {
            var motor=FindObjectOfType<UnderwaterMotor>();var go=new GameObject("Part1 isolated observer");var camera=go.AddComponent<Camera>();camera.CopyFrom(motor.origin.Camera);
            camera.enabled=false;camera.stereoTargetEye=StereoTargetEyeMask.None;camera.cullingMask&=~(1<<5);camera.nearClipPlane=.015f;camera.fieldOfView=46;camera.GetUniversalAdditionalCameraData().allowXRRendering=false;
            Vector3 center=bench.deformable.transform.position;camera.transform.SetPositionAndRotation(center+new Vector3(.78f,.56f,-.75f),Quaternion.LookRotation(new Vector3(-.81f,-.48f,.75f)));
            var target=new RenderTexture(1600,1000,24,RenderTextureFormat.ARGB32);target.Create();camera.targetTexture=target;
            var pixels=new Texture2D(1600,1000,TextureFormat.RGB24,false);var previous=RenderTexture.active;
            try{RenderPipeline.SubmitRenderRequest(camera,new UniversalRenderPipeline.SingleCameraRequest{destination=target});RenderTexture.active=target;pixels.ReadPixels(new Rect(0,0,1600,1000),0,0);pixels.Apply();File.WriteAllBytes(Folder+"/shared-loop-sand.png",pixels.EncodeToPNG());}
            finally{RenderTexture.active=previous;camera.targetTexture=null;target.Release();Destroy(target);Destroy(pixels);Destroy(go);}
        }
        void Finish()
        {
            File.WriteAllText(Folder+"/review.json",JsonUtility.ToJson(new Report{localTime=DateTime.Now.ToString("O"),passed=errors.Count==0,
                checks=checks.ToArray(),errors=errors.ToArray(),trials=trials.ToArray(),scope="Numerical model/scheduler and real Unity geometry. No human agency, physical force, audio onset or haptic sensation measurement."},true));
            Application.logMessageReceived-=Log;EditorApplication.isPlaying=false;
        }
        void OnDestroy(){Application.logMessageReceived-=Log;}
        [Serializable]class Recorded{public UnderwaterActionPerceptionLoop.LoopCondition actionPerception;}
        [Serializable]class Report{public string localTime,scope;public bool passed;public string[] checks,errors,trials;}
    }
}
