using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEditor.XR.Management;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using Object=UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterRearCameraBuild
    {
        const string Pending="UnderwaterRearCameraBuild.Pending";
        public const string ApkPath="Builds/PICO/UnderwaterGrasp-PICO.apk";
        static bool building;
        static UnderwaterRearCameraBuild(){EditorApplication.update+=ContinueBuild;}
        [MenuItem("Tools/Underwater/Research/40 Add Rear WA100 Grasp Cameras")]
        public static void Apply()
        {
            var scene=SceneManager.GetActiveScene();
            if(EditorApplication.isPlayingOrWillChangePlaymode || scene.path!=UnderwaterRadarSurveyTools.ScenePath)throw new Exception("Open survey scene outside Play");
            Directory.CreateDirectory("Assets/Underwater/Backups");
            EditorSceneManager.SaveScene(scene,"Assets/Underwater/Backups/Survey-beforeRearCamera-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".unity",true);
            var console=Object.FindObjectOfType<UnderwaterTaskConsole>();if(!console || console.views.Length!=6)throw new Exception("Expected existing six-view console");
            console.rearViews=new Camera[2];
            for(int i=0;i<2;i++)
            {
                string name=(i==0?"Pool":"Sea")+" Camera - WA100 rear grasp";
                var child=console.transform.Find(name);
                if(!child){child=new GameObject(name).transform;child.SetParent(console.transform,false);}
                var camera=child.GetComponent<Camera>();if(!camera)camera=child.gameObject.AddComponent<Camera>();
                camera.CopyFrom(console.views[i*3]);camera.enabled=false;camera.aspect=4f/3;camera.fieldOfView=65;
                camera.stereoTargetEye=StereoTargetEyeMask.None;camera.targetTexture=null;
                var data=camera.GetUniversalAdditionalCameraData();data.allowXRRendering=false;data.renderPostProcessing=false;
                data.requiresColorOption=CameraOverrideOption.Off;data.requiresDepthOption=CameraOverrideOption.On;
                console.rearViews[i]=camera;EditorUtility.SetDirty(camera);EditorUtility.SetDirty(data);
            }
            foreach(var camera in console.views){camera.aspect=4f/3;EditorUtility.SetDirty(camera);}
            EditorUtility.SetDirty(console);EditorSceneManager.MarkSceneDirty(scene);EditorSceneManager.SaveScene(scene);AssetDatabase.SaveAssets();
        }
        [MenuItem("Tools/Underwater/Research/42 Build Current Grasp Scene PICO APK")]
        public static void BuildApk()
        {
            if(EditorApplication.isPlayingOrWillChangePlaymode || SceneManager.GetActiveScene().path!=UnderwaterRadarSurveyTools.ScenePath)throw new Exception("Open current survey scene outside Play");
            var console=Object.FindObjectOfType<UnderwaterTaskConsole>();if(!console || console.rearViews==null || console.rearViews.Length!=2 || console.rearViews.Any(c=>!c))throw new Exception("Rear cameras not saved");
            if(!BuildPipeline.IsBuildTargetSupported(BuildTargetGroup.Android,BuildTarget.Android))throw new Exception("Install Unity Android Build Support first");
            var xr=XRGeneralSettingsPerBuildTarget.XRGeneralSettingsForBuildTarget(BuildTargetGroup.Android);
            if(!xr || !xr.AssignedSettings || !xr.AssignedSettings.activeLoaders.Any(l=>l && l.GetType().FullName=="Unity.XR.PXR.PXR_Loader"))throw new Exception("Native PICO Android XR loader missing");
            xr.InitManagerOnStart=true;
            PlayerSettings.SetApplicationIdentifier(BuildTargetGroup.Android,"com.boke.underwatergrasp");
            PlayerSettings.SetScriptingBackend(BuildTargetGroup.Android,ScriptingImplementation.IL2CPP);
            PlayerSettings.Android.targetArchitectures=AndroidArchitecture.ARM64;
            PlayerSettings.Android.minSdkVersion=AndroidSdkVersions.AndroidApiLevel29;
            PlayerSettings.Android.targetSdkVersion=(AndroidSdkVersions)32;
            PlayerSettings.Android.forceInternetPermission=true;
            PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.Android,false);
            PlayerSettings.SetGraphicsAPIs(BuildTarget.Android,new[]{GraphicsDeviceType.OpenGLES3});
            EditorUserBuildSettings.buildAppBundle=false;EditorUserBuildSettings.exportAsGoogleAndroidProject=false;
            EditorSceneManager.SaveScene(SceneManager.GetActiveScene());AssetDatabase.SaveAssets();
            Directory.CreateDirectory("Logs/AndroidApk");File.WriteAllText("Logs/AndroidApk/status.txt","Switching to Android ARM64 IL2CPP "+DateTime.Now.ToString("O"));
            SessionState.SetBool(Pending,true);
            if(EditorUserBuildSettings.activeBuildTarget!=BuildTarget.Android && !EditorUserBuildSettings.SwitchActiveBuildTargetAsync(BuildTargetGroup.Android,BuildTarget.Android))
            {SessionState.SetBool(Pending,false);throw new Exception("Android platform switch failed");}
        }
        static void ContinueBuild()
        {
            if(building || !SessionState.GetBool(Pending,false) || EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.isPlayingOrWillChangePlaymode || EditorUserBuildSettings.activeBuildTarget!=BuildTarget.Android)return;
            SessionState.SetBool(Pending,false);building=true;
            // Imported robot meshes are already serialized in the scene. Assimp's
            // desktop binaries are only needed for URDF mesh import, never Android.
            // Filter this build without modifying cached package importer metadata.
            var desktopImporters=PluginImporter.GetAllImporters().Where(p=>
                p.assetPath.StartsWith("Packages/com.unity.robotics.urdf-importer/",StringComparison.Ordinal) &&
                p.assetPath.Contains("/AssimpNet/Native/")).ToArray();
            try
            {
                foreach(var importer in desktopImporters)importer.SetIncludeInBuildDelegate(path=>false);
                Directory.CreateDirectory("Builds/PICO");File.WriteAllText("Logs/AndroidApk/status.txt","Building APK "+DateTime.Now.ToString("O"));
                var report=BuildPipeline.BuildPlayer(new BuildPlayerOptions{scenes=new[]{UnderwaterRadarSurveyTools.ScenePath},target=BuildTarget.Android,locationPathName=ApkPath,options=BuildOptions.None});
                var steps=report.steps.SelectMany(s=>s.messages).Where(m=>m.type==LogType.Error || m.type==LogType.Exception || m.type==LogType.Warning).Select(m=>m.type+": "+m.content).ToArray();
                var result=new BuildResultData{time=DateTime.Now.ToString("O"),result=report.summary.result.ToString(),path=Path.GetFullPath(ApkPath),bytes=report.summary.totalSize,seconds=report.summary.totalTime.TotalSeconds,errors=report.summary.totalErrors,warnings=report.summary.totalWarnings,messages=steps,scene=UnderwaterRadarSurveyTools.ScenePath};
                File.WriteAllText("Logs/AndroidApk/build-result.json",JsonUtility.ToJson(result,true));
                File.WriteAllText("Logs/AndroidApk/status.txt",result.result+" "+result.path);
                if(report.summary.result!=BuildResult.Succeeded)Debug.LogError("PICO APK build failed; see Logs/AndroidApk/build-result.json");
            }
            catch(Exception e){File.WriteAllText("Logs/AndroidApk/status.txt",e.ToString());Debug.LogException(e);}
            finally{foreach(var importer in desktopImporters)if(importer)importer.SetIncludeInBuildDelegate(null);building=false;}
        }
        [Serializable]class BuildResultData{public string time,result,path,scene;public ulong bytes;public double seconds;public int errors,warnings;public string[] messages;}
    }
}
