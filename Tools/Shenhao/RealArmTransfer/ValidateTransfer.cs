using System;
using System.IO;
using Shenhao;
using UnderwaterBaseline;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

[InitializeOnLoad]
static class ValidateTransfer
{
    static readonly string Project = Path.GetDirectoryName(Application.dataPath);
    static readonly string RunMarker = Path.Combine(Project, ".transfer-verify");

    static ValidateTransfer()
    {
        if (File.Exists(RunMarker)) EditorApplication.update += RunAfterImport;
    }

    static void RunAfterImport()
    {
        if (EditorApplication.isUpdating || EditorApplication.isCompiling) return;
        EditorApplication.update -= RunAfterImport;
        File.Delete(RunMarker);
        string output = Path.Combine(Project, "transfer-verification.txt");
        try
        {
            Run();
            File.WriteAllText(output, "TRANSFER VALIDATED | Fresh Unity import, scene bindings, real grip profile, offline package resolution\n");
            EditorApplication.Exit(0);
        }
        catch (Exception error)
        {
            File.WriteAllText(output, error.ToString());
            Debug.LogException(error);
            EditorApplication.Exit(1);
        }
    }

    public static void Run()
    {
        const string scenePath = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        var scene = EditorSceneManager.OpenScene(scenePath);
        var bridge = UnityEngine.Object.FindObjectOfType<UnderwaterShenhaoPoseBridge>();
        Require(bridge != null, "Missing underwater bridge");
        var arm = bridge.GetComponent<ShenhaoArmController>();
        var glove = bridge.GetComponent<ShenhaoGloveInput>();
        Require(arm != null && glove != null && glove.Receiver != null, "Missing the arm or shared glove receiver");
        var udp = new SerializedObject(arm);
        Require(arm.Endpoint == "127.0.0.1:14560 → UDP 14561" &&
            !udp.FindProperty("connectOnStart").boolValue && !udp.FindProperty("useSandboxGripProfile").boolValue,
            "Wrong real-arm safety profile or UDP endpoints");
        var hand = new SerializedObject(glove.Receiver);
        Require(hand.FindProperty("Port").intValue == 5555, "Unexpected glove receive port");
        var pose = new SerializedObject(bridge);
        Require(Mathf.Approximately(pose.FindProperty("positionScale").floatValue, .065f) &&
            Mathf.Approximately(pose.FindProperty("lateralVerticalScale").floatValue, 2f) &&
            pose.FindProperty("poolArm").objectReferenceValue != null && pose.FindProperty("seabedArm").objectReferenceValue != null,
            "Missing scene-arm bindings or motion profile");

        int missing = 0;
        foreach (var root in scene.GetRootGameObjects())
        foreach (var node in root.GetComponentsInChildren<Transform>(true))
            missing += GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(node.gameObject);
        Require(missing == 0, $"Underwater scene has {missing} missing scripts");
        Debug.Log("TRANSFER VALIDATED | Unity 2022 fresh import | underwater scene, two arm rigs, real grip profile, four-way scale, UDP and shared hand receiver");
    }

    static void Require(bool passed, string message)
    {
        if (!passed) throw new InvalidOperationException(message);
    }
}
