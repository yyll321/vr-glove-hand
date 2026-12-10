using System;
using UnityEngine;
#if !UNITY_ANDROID || UNITY_EDITOR
using UnityEngine.UI;
#endif
#if UNITY_ANDROID && !UNITY_EDITOR
using Unity.XR.PXR;
#endif

namespace UnderwaterBaseline
{
    internal sealed class UnderwaterPicoMenuDisplay : IDisposable
    {
        const int Width = 960;
        const int Height = 640;
        const int LeftMargin = 36;
        const int TopMargin = 24;
        static readonly int[] QuadTriangles = { 0, 1, 2, 0, 2, 3 };

        readonly GameObject surface;
        readonly RenderTexture image;
        readonly TextGenerator layout = new TextGenerator();
        readonly TextGenerationSettings textSettings;
        readonly Material glyphMaterial;
        string text = "";
        bool dirty = true;

        public UnderwaterPicoMenuDisplay(Camera eyeCamera)
        {
            image = new RenderTexture(Width, Height, 0, RenderTextureFormat.ARGB32)
            {
                name = "Shenhao menu texture",
                filterMode = FilterMode.Bilinear,
                wrapMode = TextureWrapMode.Clamp,
            };
            image.Create();
            glyphMaterial = new Material(Resources.Load<Shader>("ShenhaoMenuGlyphs"));
            textSettings = new TextGenerationSettings
            {
                font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf"),
                fontSize = 36,
                generationExtents = new Vector2(Width - 2 * LeftMargin, Height - 2 * TopMargin),
                pivot = new Vector2(0, 1),
                textAnchor = TextAnchor.UpperLeft,
                scaleFactor = 1,
                lineSpacing = 1.04f,
                color = new Color32(241, 247, 252, 255),
                horizontalOverflow = HorizontalWrapMode.Wrap,
                verticalOverflow = VerticalWrapMode.Truncate,
                richText = true,
            };

            // Compose the flat menu over both eyes, independently of scene depth and the underwater pass.
#if UNITY_ANDROID && !UNITY_EDITOR
            surface = new GameObject("Shenhao PICO controls");
#else
            surface = new GameObject("Shenhao PICO controls", typeof(RectTransform));
#endif
            surface.SetActive(false);
            surface.transform.SetParent(eyeCamera.transform, false);
            surface.transform.localPosition = new Vector3(0, -.04f, .94f);
            const float widthMetres = .82f;
            float heightMetres = widthMetres * Height / Width;
#if UNITY_ANDROID && !UNITY_EDITOR
            surface.transform.localScale = new Vector3(widthMetres, heightMetres, 1);
            var overlay = surface.AddComponent<PXR_CompositionLayer>();
            overlay.overlayShape = PXR_CompositionLayer.OverlayShape.Quad;
            overlay.overlayType = PXR_CompositionLayer.OverlayType.Overlay;
            overlay.textureType = PXR_CompositionLayer.TextureType.DynamicTexture;
            overlay.isDynamic = true;
            overlay.useTextureAlphaBlending = false;
            overlay.layerTextures[0] = image;
            overlay.layerTextures[1] = image;
#else
            surface.layer = 5;
            var canvas = surface.AddComponent<Canvas>();
            canvas.renderMode = RenderMode.WorldSpace;
            canvas.worldCamera = eyeCamera;
            var preview = surface.AddComponent<RawImage>();
            preview.rectTransform.sizeDelta = new Vector2(widthMetres, heightMetres);
            preview.texture = image;
            preview.raycastTarget = false;
#endif
        }

        public void SetText(string value)
        {
            if (text == value) return;
            text = value;
            dirty = true;
        }

        public void SetVisible(bool visible)
        {
            if (surface.activeSelf != visible) surface.SetActive(visible);
            dirty |= visible;
        }

        public bool RenderIfNeeded()
        {
            if (!dirty || !surface.activeSelf) return false;
            if (!layout.Populate(text, textSettings) || layout.vertexCount < 4) return false;
            glyphMaterial.mainTexture = textSettings.font.material.mainTexture;
            var vertices = layout.verts;
            var previous = RenderTexture.active;
            bool previousSrgb = GL.sRGBWrite;
            GL.PushMatrix();
            try
            {
                RenderTexture.active = image;
                GL.sRGBWrite = QualitySettings.activeColorSpace == ColorSpace.Linear && image.sRGB;
                GL.Clear(false, true, new Color32(14, 29, 43, 255));
                GL.LoadPixelMatrix(0, Width, 0, Height);
                if (!glyphMaterial.SetPass(0)) return false;
                GL.Begin(GL.TRIANGLES);
                for (int quad = 0; quad + 3 < vertices.Count; quad += 4)
                {
                    foreach (int index in QuadTriangles)
                    {
                        var vertex = vertices[quad + index];
                        GL.Color(vertex.color);
                        GL.TexCoord2(vertex.uv0.x, vertex.uv0.y);
                        GL.Vertex3(LeftMargin + vertex.position.x, Height - TopMargin + vertex.position.y, 0);
                    }
                }
                GL.End();
                dirty = false;
                return true;
            }
            finally
            {
                GL.PopMatrix();
                RenderTexture.active = previous;
                GL.sRGBWrite = previousSrgb;
            }
        }

        public void Dispose()
        {
            surface.SetActive(false);
            UnityEngine.Object.Destroy(surface);
            UnityEngine.Object.Destroy(image);
            UnityEngine.Object.Destroy(glyphMaterial);
            ((IDisposable)layout).Dispose();
        }
    }
}
