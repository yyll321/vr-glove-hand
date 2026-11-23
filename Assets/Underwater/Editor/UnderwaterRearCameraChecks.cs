using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterRearCameraChecks
    {
        const string Key="UnderwaterRearCameraChecks";
        static UnderwaterRearCameraChecks(){EditorApplication.playModeStateChanged+=s=>{if(s==PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(Key,false)){SessionState.SetBool(Key,false);new GameObject("Rear camera verification").AddComponent<UnderwaterRearCameraProbe>();}};}
        [MenuItem("Tools/Underwater/Research/41 Verify Simultaneous Rear Camera Panel")]
        public static void Run(){SessionState.SetBool(Key,true);UnderwaterPhysicsTestMode.Enter();}
    }
    public sealed class UnderwaterRearCameraProbe:MonoBehaviour
    {
        [Serializable]class Report{public string time,scope="Editor rendering and wrist-following regression; standalone PICO rendering/performance unmeasured.";public bool passed;public string[] checks,errors;}
        readonly List<string> checks=new List<string>(),errors=new List<string>();
        void Check(bool ok,string text){(ok?checks:errors).Add(text);}
        void Log(string text,string stack,LogType type){if(type==LogType.Error||type==LogType.Exception)errors.Add(text);}
        IEnumerator Start()
        {
            Application.logMessageReceived+=Log;Directory.CreateDirectory("Logs/RearCamera");yield return new WaitForSecondsRealtime(2);
            var console=Object.FindObjectOfType<UnderwaterTaskConsole>();var motor=console.motor;motor.enabled=false;console.enabled=false;
            foreach(var task in console.tasks){task.enabled=false;task.arm.enabled=false;task.glove.enabled=false;}
            Check(console.rearViews.Length==2 && console.rearViews.All(c=>c && !c.enabled && c.stereoTargetEye==StereoTargetEyeMask.None),"Both areas have disabled automatic/non-stereo rear cameras");
            Check(console.Panel.GetComponentsInChildren<RawImage>(true).Any(i=>i.texture==console.Preview) && console.Panel.GetComponentsInChildren<RawImage>(true).Any(i=>i.texture==console.RearPreview),"Selected and rear render textures are both bound to panel");
            Check(console.panelWidth==.47f,"Compact physical panel width retained at 0.47 m");
            Vector3 origin=motor.transform.position;
            for(int region=0;region<2;region++)
            {
                motor.transform.position=origin+Vector3.right*((region==1?62:0)-motor.origin.Camera.transform.position.x);
                for(int view=0;view<3;view++)
                {
                    console.SelectView(view);console.Capture();
                    var primary=Capture(console.Preview);var rear=Capture(console.RearPreview);
                    File.WriteAllBytes("Logs/RearCamera/"+(region==0?"pool":"seabed")+"-"+view+"-main.png",primary.EncodeToPNG());
                    File.WriteAllBytes("Logs/RearCamera/"+(region==0?"pool":"seabed")+"-"+view+"-rear.png",rear.EncodeToPNG());
                    Check(Visible(primary) && Visible(rear),(region==0?"Pool":"Seabed")+" view "+view+": both images render visible content");
                    Check(console.views[region*3+view].targetTexture!=console.rearViews[region].targetTexture,"Separate textures avoid rear view overwriting primary");
                    Object.Destroy(primary);Object.Destroy(rear);
                }
                var arm=console.arms.First(a=>a.SeabedArea==(region==1));var camera=console.rearViews[region];
                Vector3 before=camera.transform.position,saved=arm.transform.position;
                arm.transform.position+=new Vector3(.03f,.02f,0);arm.Contact.Hand.SyncMountedRoot();console.Capture();
                Check(Vector3.Distance(camera.transform.position-before,new Vector3(.03f,.02f,0))<.002f,"Rear camera follows "+arm.name+" with constant wrist-relative offset");
                arm.transform.position=saved;arm.Contact.Hand.SyncMountedRoot();
            }
            motor.transform.position=origin;
            File.WriteAllText("Logs/RearCamera/results.json",JsonUtility.ToJson(new Report{time=DateTime.Now.ToString("O"),passed=errors.Count==0,checks=checks.ToArray(),errors=errors.ToArray()},true));
            Application.logMessageReceived-=Log;EditorApplication.isPlaying=false;
        }
        static Texture2D Capture(RenderTexture rt)
        {var old=RenderTexture.active;RenderTexture.active=rt;var image=new Texture2D(rt.width,rt.height,TextureFormat.RGB24,false);image.ReadPixels(new Rect(0,0,rt.width,rt.height),0,0);image.Apply();RenderTexture.active=old;return image;}
        static bool Visible(Texture2D image){var pixels=image.GetPixels();return pixels.Average(p=>p.grayscale)>.015f && pixels.Any(p=>p.maxColorComponent>.10f);}
    }
}
