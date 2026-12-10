using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.XR.Management;
using UnityEngine;
using UnityEngine.Rendering;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    internal static class BuildShenhaoPico
    {
        const string Scene = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        const string Apk = "Builds/PICO/Shenhao-WaterArm-PICO.apk";
        const string Log = "Logs/Shenhao/PicoStandalone";
        const string Pending = "Shenhao.Pico.PendingBuild";
        const string Backup = "Shenhao.Pico.PreBuildSettings";
        const BuildTarget Target = BuildTarget.Android;
        const BuildTargetGroup Group = BuildTargetGroup.Android;
        static bool busy;

        static BuildShenhaoPico() => EditorApplication.update += Tick;

        [MenuItem("Tools/Shenhao/Build Standalone PICO APK")]
        public static void Request()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Exit Play before building the standalone PICO APK.");
            if (!BuildPipeline.IsBuildTargetSupported(Group, Target))
                throw new InvalidOperationException("Install Android Build Support, NDK and OpenJDK for this Unity Editor.");
            if (!AssetDatabase.LoadAssetAtPath<SceneAsset>(Scene))
                throw new InvalidOperationException("The saved underwater survey scene is missing.");
            var xr = XRGeneralSettingsPerBuildTarget.XRGeneralSettingsForBuildTarget(Group);
            if (!xr || !xr.InitManagerOnStart || !xr.AssignedSettings ||
                !xr.AssignedSettings.activeLoaders.Any(loader => loader && loader.GetType().FullName == "Unity.XR.PXR.PXR_Loader"))
                throw new InvalidOperationException("Enable the native PICO Android XR loader and Initialize XR on Startup.");

            Directory.CreateDirectory(Log);
            var settings = Settings.Save();
            SessionState.SetString(Backup, JsonUtility.ToJson(settings));
            try
            {
                SetPicoSettings();
                SessionState.SetBool(Pending, true);
                Status("Switching to Android ARM64 IL2CPP");
                if (EditorUserBuildSettings.activeBuildTarget != Target &&
                    !EditorUserBuildSettings.SwitchActiveBuildTargetAsync(Group, Target))
                    throw new InvalidOperationException("Android platform switch failed.");
            }
            catch
            {
                SessionState.SetBool(Pending, false);
                settings.Restore();
                throw;
            }
        }

        static void SetPicoSettings()
        {
            PlayerSettings.productName = "Shenhao Water Arm";
            PlayerSettings.bundleVersion = "0.3";
            PlayerSettings.Android.bundleVersionCode = 3;
            PlayerSettings.SetApplicationIdentifier(Group, "com.boke.shenhao.waterarm");
            PlayerSettings.SetScriptingBackend(Group, ScriptingImplementation.IL2CPP);
            PlayerSettings.Android.targetArchitectures = AndroidArchitecture.ARM64;
            PlayerSettings.Android.minSdkVersion = AndroidSdkVersions.AndroidApiLevel29;
            PlayerSettings.Android.targetSdkVersion = (AndroidSdkVersions)32;
            PlayerSettings.Android.forceInternetPermission = true;
            PlayerSettings.Android.useCustomKeystore = false;
            PlayerSettings.SetUseDefaultGraphicsAPIs(Target, false);
            PlayerSettings.SetGraphicsAPIs(Target, new[] { GraphicsDeviceType.OpenGLES3 });
            EditorUserBuildSettings.buildAppBundle = false;
            EditorUserBuildSettings.exportAsGoogleAndroidProject = false;
        }

        static void Tick()
        {
            if (busy || EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.isPlayingOrWillChangePlaymode)
                return;
            string request = Path.Combine(Log, "build.request");
            if (!SessionState.GetBool(Pending, false))
            {
                if (!File.Exists(request)) return;
                File.Delete(request);
                try { Request(); }
                catch (Exception error) { Status(error.ToString()); Debug.LogException(error); }
                return;
            }
            if (EditorUserBuildSettings.activeBuildTarget != Target) return;
            busy = true;
            SessionState.SetBool(Pending, false);
            var settings = JsonUtility.FromJson<Settings>(SessionState.GetString(Backup, ""));
            var desktopModelImporters = PluginImporter.GetAllImporters().Where(p =>
                p.assetPath.StartsWith("Packages/com.unity.robotics.urdf-importer/", StringComparison.Ordinal) &&
                p.assetPath.Contains("/AssimpNet/Native/")).ToArray();
            try
            {
                foreach (var importer in desktopModelImporters) importer.SetIncludeInBuildDelegate(_ => false);
                Directory.CreateDirectory(Path.GetDirectoryName(Apk));
                Status("Building the standalone PICO APK");
                var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
                {
                    scenes = new[] { Scene }, target = Target, locationPathName = Apk, options = BuildOptions.None
                });
                var result = report.summary;
                var messages = report.steps.SelectMany(step => step.messages)
                    .Where(message => message.type == LogType.Error || message.type == LogType.Exception)
                    .Select(message => message.content);
                File.WriteAllLines(Path.Combine(Log, "errors.txt"), messages);
                Status($"{result.result} | {Path.GetFullPath(Apk)} | {result.totalErrors} errors | {result.totalWarnings} warnings");
                if (result.result != BuildResult.Succeeded) Debug.LogError("Standalone APK build failed. See " + Log);
            }
            catch (Exception error) { Status(error.ToString()); Debug.LogException(error); }
            finally
            {
                foreach (var importer in desktopModelImporters) if (importer) importer.SetIncludeInBuildDelegate(null);
                settings.Restore();
                if (settings.previousPlatform != Target)
                    EditorUserBuildSettings.SwitchActiveBuildTargetAsync(
                        BuildPipeline.GetBuildTargetGroup(settings.previousPlatform), settings.previousPlatform);
                busy = false;
            }
        }

        static void Status(string result)
        {
            Directory.CreateDirectory(Log);
            File.WriteAllText(Path.Combine(Log, "status.txt"), result + Environment.NewLine);
        }

        [Serializable]
        sealed class Settings
        {
            public string name, identifier, version;
            public int versionCode;
            public BuildTarget previousPlatform;
            public ScriptingImplementation backend;
            public AndroidArchitecture architecture;
            public AndroidSdkVersions min, target;
            public bool internet, customKeystore, defaultGraphics, bundle, exportProject;
            public GraphicsDeviceType[] graphics;

            public static Settings Save() => new Settings
            {
                name = PlayerSettings.productName, identifier = PlayerSettings.GetApplicationIdentifier(Group),
                version = PlayerSettings.bundleVersion, versionCode = PlayerSettings.Android.bundleVersionCode,
                previousPlatform = EditorUserBuildSettings.activeBuildTarget, backend = PlayerSettings.GetScriptingBackend(Group),
                architecture = PlayerSettings.Android.targetArchitectures, min = PlayerSettings.Android.minSdkVersion,
                target = PlayerSettings.Android.targetSdkVersion, internet = PlayerSettings.Android.forceInternetPermission,
                customKeystore = PlayerSettings.Android.useCustomKeystore, defaultGraphics = PlayerSettings.GetUseDefaultGraphicsAPIs(Target),
                graphics = PlayerSettings.GetGraphicsAPIs(Target), bundle = EditorUserBuildSettings.buildAppBundle,
                exportProject = EditorUserBuildSettings.exportAsGoogleAndroidProject
            };

            public void Restore()
            {
                PlayerSettings.productName = name;
                PlayerSettings.bundleVersion = version;
                PlayerSettings.Android.bundleVersionCode = versionCode;
                PlayerSettings.SetApplicationIdentifier(Group, identifier);
                PlayerSettings.SetScriptingBackend(Group, backend);
                PlayerSettings.Android.targetArchitectures = architecture;
                PlayerSettings.Android.minSdkVersion = min;
                PlayerSettings.Android.targetSdkVersion = target;
                PlayerSettings.Android.forceInternetPermission = internet;
                PlayerSettings.Android.useCustomKeystore = customKeystore;
                PlayerSettings.SetGraphicsAPIs(Target, graphics);
                PlayerSettings.SetUseDefaultGraphicsAPIs(Target, defaultGraphics);
                EditorUserBuildSettings.buildAppBundle = bundle;
                EditorUserBuildSettings.exportAsGoogleAndroidProject = exportProject;
            }
        }
    }
}
