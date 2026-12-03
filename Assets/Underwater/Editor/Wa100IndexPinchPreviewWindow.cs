using System.Linq;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline.Editor
{
    public sealed class Wa100IndexPinchPreviewWindow : EditorWindow
    {
        Wa100JointPoseHold heldHand;
        Wa100JointPoseHold selectedHand;
        string unavailable;
        int heldControl;

        [MenuItem("Tools/Underwater/WA100/Index Pinch Preview")]
        static void Open()
        {
            var window = GetWindow<Wa100IndexPinchPreviewWindow>("WA100 拇–食锚点");
            window.minSize = new Vector2(310, 135);
            window.Show();
        }

        void OnGUI()
        {
            if (!EditorApplication.isPlaying)
            {
                EditorGUILayout.HelpBox("进入 Play 后预览拇指与食指的捏合。", MessageType.Info);
                return;
            }
            var hands = FindObjectsOfType<UnderwaterGraspTask>()
                .Where(t => t.isActiveAndEnabled && t.glove)
                .Select(t => new { task = t, hold = t.glove.GetComponent<Wa100JointPoseHold>() })
                .Where(t => t.hold && t.hold.isActiveAndEnabled)
                .OrderBy(t => t.task.name).ToArray();
            if (hands.Length == 0)
            {
                Release();
                EditorGUILayout.HelpBox("当前区域没有启用的 WA100 手。", MessageType.Warning);
                return;
            }

            int previous = System.Array.FindIndex(hands, t => t.hold == selectedHand);
            int choice = EditorGUILayout.Popup("WA100", Mathf.Max(previous, 0), hands.Select(t => t.task.name).ToArray());
            selectedHand = hands[choice].hold;
            if (heldHand && heldHand != selectedHand) Release();
            EditorGUILayout.LabelField("先在空中张开手，再按住预览。");

            var label = new GUIContent("按住预览拇指–食指捏合");
            var style = GUI.skin.button;
            Rect rect = GUILayoutUtility.GetRect(label, style, GUILayout.Height(30));
            int id = GUIUtility.GetControlID(FocusType.Passive, rect);
            var evt = Event.current;
            switch (evt.GetTypeForControl(id))
            {
                case EventType.MouseDown:
                    if (evt.button == 0 && rect.Contains(evt.mousePosition))
                    {
                        unavailable = null;
                        if (selectedHand.SetIndexPinchPreview(true))
                        {
                            heldHand = selectedHand;
                            heldControl = GUIUtility.hotControl = id;
                        }
                        else unavailable = "当前手的关节绑定或限位与锚点不匹配。";
                        evt.Use();
                    }
                    break;
                case EventType.MouseUp:
                    if (GUIUtility.hotControl == id && evt.button == 0)
                    {
                        Release();
                        evt.Use();
                    }
                    break;
                case EventType.Repaint:
                    style.Draw(rect, label, rect.Contains(evt.mousePosition), heldHand, false, false);
                    break;
            }
            EditorGUILayout.LabelField(heldHand
                ? (heldHand.IndexPinchPreviewReached ? "已到达锚点" : "正在沿限速路径接近")
                : unavailable ?? "松手后恢复");
        }

        void OnInspectorUpdate() => Repaint();
        void OnLostFocus() => Release();
        void OnDisable() => Release();
        void Release()
        {
            if (heldHand) heldHand.SetIndexPinchPreview(false);
            if (heldControl != 0 && GUIUtility.hotControl == heldControl) GUIUtility.hotControl = 0;
            heldHand = null;
            heldControl = 0;
        }
    }
}
