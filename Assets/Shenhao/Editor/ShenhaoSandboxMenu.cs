using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Shenhao
{
    static class ShenhaoSandboxMenu
    {
        const string DemoPath = "Assets/Shenhao/Scenes/ShenhaoSandbox.unity";

        [MenuItem("Tools/Shenhao/Open Sandbox Demo")]
        public static void OpenDemo()
        {
            if (EditorApplication.isPlaying)
            {
                Debug.LogWarning("请退出 Play 模式再打开 Shenhao 沙箱场景。");
                return;
            }
            if (EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
            {
                EditorSceneManager.OpenScene(DemoPath);
                Debug.Log($"Opened {DemoPath}");
            }
        }
    }
}
