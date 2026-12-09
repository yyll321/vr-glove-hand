using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Shenhao
{
    static class ShenhaoPackageExport
    {
        const string Menu = "Tools/Shenhao/Portable/";
        const string OpenDemoMenu = Menu + "Open or Create Demo";
        const string ValidateMenu = Menu + "Validate Package Contents";
        const string ExportMenu = Menu + "Export Unity Package...";
        const string SceneFolder = "Assets/Shenhao/Scenes";
        const string ScenePath = SceneFolder + "/ShenhaoPortable.unity";

        // Explicit paths keep scene customizations, hardware SDKs and editor settings out of the archive.
        static readonly string[] AssetsToExport =
        {
            "Assets/Shenhao/Runtime/ShenhaoArmController.cs",
            "Assets/Shenhao/Runtime/ShenhaoArmDemo.cs",
            "Assets/Shenhao/Runtime/ShenhaoArmView.cs",
            "Assets/Shenhao/Runtime/ShenhaoGloveInput.cs",
            "Assets/Shenhao/Runtime/ShenhaoHandDriverUdp.cs",
            "Assets/Shenhao/Runtime/ShenhaoLatency.cs",
            "Assets/Shenhao/Runtime/ShenhaoUdp.cs",
            "Assets/Shenhao/Runtime/ShenhaoXrJog.cs",
            "Assets/Shenhao/Editor/ShenhaoPackageExport.cs",
            "Assets/Shenhao/PORTABLE.md"
        };

        [MenuItem(OpenDemoMenu, false, 10)]
        static void OpenOrCreateDemo()
        {
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                return;
            if (AssetDatabase.LoadAssetAtPath<SceneAsset>(ScenePath) != null)
            {
                EditorSceneManager.OpenScene(ScenePath);
                return;
            }

            if (!AssetDatabase.IsValidFolder(SceneFolder))
                AssetDatabase.CreateFolder("Assets/Shenhao", "Scenes");
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var root = new GameObject("Shenhao Portable Sandbox");
            root.AddComponent<ShenhaoArmDemo>();
            if (!EditorSceneManager.SaveScene(scene, ScenePath))
                Debug.LogError("无法保存 Shenhao 示例场景。请用 File → Save As 保存当前场景。", root);
        }

        [MenuItem(ValidateMenu, false, 11)]
        public static void ValidatePackageContents()
        {
            CheckContents();
            Debug.Log($"Shenhao 便携包清单已通过检查（{AssetsToExport.Length} 个文件）。\n" +
                string.Join("\n", AssetsToExport));
        }

        [MenuItem(ExportMenu, false, 12)]
        static void Export()
        {
            CheckContents();
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            string outputDirectory = Path.Combine(projectRoot, "Logs", "Shenhao", "Package");
            Directory.CreateDirectory(outputDirectory);
            string path = EditorUtility.SaveFilePanel("导出 Shenhao Unity 便携包", outputDirectory,
                "Shenhao-Unity-Controls", "unitypackage");
            if (string.IsNullOrEmpty(path))
                return;

            AssetDatabase.ExportPackage(AssetsToExport, path, ExportPackageOptions.Default);
            var file = new FileInfo(path);
            if (!file.Exists || file.Length == 0)
                throw new IOException($"Shenhao Unity 便携包导出失败 · {path}");
            Debug.Log($"Shenhao Unity 便携包已导出 · {file.Length:N0} 字节 · {file.FullName}");
        }

        [MenuItem(OpenDemoMenu, true)]
        [MenuItem(ValidateMenu, true)]
        [MenuItem(ExportMenu, true)]
        static bool Available() => !EditorApplication.isPlayingOrWillChangePlaymode;

        static void CheckContents()
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            var included = new HashSet<string>(AssetsToExport, StringComparer.Ordinal);
            foreach (string path in AssetsToExport)
            {
                if (!File.Exists(Path.Combine(projectRoot, path)) || string.IsNullOrEmpty(AssetDatabase.AssetPathToGUID(path)))
                    throw new InvalidOperationException($"Shenhao 便携包缺少文件 · {path}");
            }
            foreach (string dependency in AssetDatabase.GetDependencies(AssetsToExport, true))
            {
                if (dependency.StartsWith("Assets/", StringComparison.Ordinal) && !included.Contains(dependency))
                    throw new InvalidOperationException($"Shenhao 便携包含未列入清单的项目依赖 · {dependency}");
            }
        }
    }
}
