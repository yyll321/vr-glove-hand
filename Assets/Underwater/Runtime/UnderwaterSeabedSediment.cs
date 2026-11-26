using System.Collections.Generic;
using UnityEngine;

namespace UnderwaterBaseline
{
    public sealed class UnderwaterSeabedSediment : MonoBehaviour
    {
        public Mesh bedMesh;
        public MeshCollider support;
        public int columns = 100, rows = 160;

        Mesh coarse;
        Vector3[] bedVertices;
        Vector3[] compactedVertices;
        UnderwaterDeformableSand activeDetail;
        Bounds changedBounds;
        bool compactionDirty;
        readonly List<int> indices = new List<int>();
        Vector2Int detailStart = new Vector2Int(-1, -1);
        int detailCols, detailRows;

        public Bounds Footprint => GetComponent<MeshRenderer>().bounds;

        public bool Contains(Vector3 world)
        {
            var bounds = Footprint;
            return world.x >= bounds.min.x && world.x <= bounds.max.x &&
                   world.z >= bounds.min.z && world.z <= bounds.max.z;
        }

        public float RestHeightAt(Vector3 world) => SampleHeight(world, true);

        public float CompactionAt(Vector3 world) => UnloadedHeightAt(world) - RestHeightAt(world);

        internal float UnloadedHeightAt(Vector3 world) => SampleHeight(world, false);

        float SampleHeight(Vector3 world, bool includeCompaction)
        {
            if (!Application.isPlaying || bedVertices == null || bedVertices.Length != bedMesh.vertexCount)
                bedVertices = bedMesh.vertices;
            var vertices = includeCompaction && compactedVertices != null && compactedVertices.Length == bedVertices.Length
                ? compactedVertices : bedVertices;
            Vector3 p = transform.InverseTransformPoint(world);
            var bounds = bedMesh.bounds;
            float gx = Mathf.Clamp((p.x - bounds.min.x) / bounds.size.x * columns, 0, columns);
            float gz = Mathf.Clamp((p.z - bounds.min.z) / bounds.size.z * rows, 0, rows);
            int x = Mathf.Min(columns - 1, (int)gx), z = Mathf.Min(rows - 1, (int)gz);
            float u = gx - x, v = gz - z;
            int i = z * (columns + 1) + x, j = i + columns + 1;
            // Match the two actual triangles of the coarse quad at its edge.
            float height = u + v <= 1
                ? vertices[i].y * (1 - u - v) + vertices[i + 1].y * u + vertices[j].y * v
                : vertices[j + 1].y * (u + v - 1) + vertices[j].y * (1 - u) + vertices[i + 1].y * (1 - v);
            return transform.position.y + height;
        }

        internal void CompactFootprint(Vector3 world, Vector3 forward, float lengthRadius, float widthRadius, float depth)
        {
            if (bedVertices == null || bedVertices.Length != bedMesh.vertexCount) bedVertices = bedMesh.vertices;
            if (compactedVertices == null || compactedVertices.Length != bedVertices.Length)
                compactedVertices = (Vector3[])bedVertices.Clone();

            var centre = transform.InverseTransformPoint(world);
            var bounds = bedMesh.bounds;
            float radius = Mathf.Max(lengthRadius, widthRadius);
            float dx = bounds.size.x / columns, dz = bounds.size.z / rows;
            int x0 = Mathf.Clamp(Mathf.FloorToInt((centre.x - radius - bounds.min.x) / dx), 0, columns);
            int x1 = Mathf.Clamp(Mathf.CeilToInt((centre.x + radius - bounds.min.x) / dx), 0, columns);
            int z0 = Mathf.Clamp(Mathf.FloorToInt((centre.z - radius - bounds.min.z) / dz), 0, rows);
            int z1 = Mathf.Clamp(Mathf.CeilToInt((centre.z + radius - bounds.min.z) / dz), 0, rows);
            Vector3 right = Vector3.Cross(Vector3.up, forward);
            for (int z = z0; z <= z1; z++)
            for (int x = x0; x <= x1; x++)
            {
                int index = z * (columns + 1) + x;
                Vector3 vertex = transform.TransformPoint(bedVertices[index]);
                Vector3 delta = vertex - world;
                float longitudinal = Vector3.Dot(delta, forward) / lengthRadius;
                float lateral = Vector3.Dot(delta, right) / widthRadius;
                float radiusSquared = longitudinal * longitudinal + lateral * lateral;
                if (radiusSquared >= 1f) continue;
                float falloff = 1 - Mathf.SmoothStep(0, 1, radiusSquared);
                float height = bedVertices[index].y - depth * falloff;
                if (height >= compactedVertices[index].y - .001f) continue;
                compactedVertices[index].y = height;
                if (compactionDirty) changedBounds.Encapsulate(vertex);
                else changedBounds = new Bounds(vertex, Vector3.zero);
                compactionDirty = true;
            }
        }

        internal void PublishCompaction()
        {
            if (!compactionDirty) return;
            compactionDirty = false;
            EnsureCoarseSurface();
            support.sharedMesh = null;
            coarse.vertices = compactedVertices;
            coarse.RecalculateNormals();
            coarse.RecalculateBounds();
            // Bounds in XZ only. The detail's visible hills need not have the
            // same Y extent as the old coarse surface sampled before compression.
            if (activeDetail)
            {
                Vector3 p = activeDetail.transform.position;
                if (changedBounds.min.x <= p.x + activeDetail.width * .5f &&
                    changedBounds.max.x >= p.x - activeDetail.width * .5f &&
                    changedBounds.min.z <= p.z + activeDetail.length * .5f &&
                    changedBounds.max.z >= p.z - activeDetail.length * .5f)
                    activeDetail.MoveSedimentDetail(p);
            }
            support.sharedMesh = coarse;
        }

        public void PositionForContacts(UnderwaterDeformableSand detail, Collider[] contacts)
        {
            if (contacts == null) return;
            Bounds contactRegion = default;
            bool found = false;
            foreach (var shape in contacts)
            {
                if (!shape || !shape.enabled || shape.isTrigger || !shape.gameObject.activeInHierarchy ||
                    shape is MeshCollider mesh && !mesh.convex) continue;
                var b = shape.bounds;
                if (!Contains(b.center)) continue;
                float y = RestHeightAt(b.center);
                if (b.min.y > y + .03f || b.max.y < y - detail.maximumDepth) continue;
                if (!found) contactRegion = b;
                else contactRegion.Encapsulate(b);
                found = true;
            }
            if (!found) return;
            float margin = detail.edgeWidth * 4;
            var p = detail.transform.position;
            if (Mathf.Abs(p.x - contactRegion.center.x) + contactRegion.extents.x < detail.width * .5f - margin &&
                Mathf.Abs(p.z - contactRegion.center.z) + contactRegion.extents.z < detail.length * .5f - margin) return;
            PositionDetail(detail, contactRegion.center);
        }

        public void PositionDetail(UnderwaterDeformableSand detail, Vector3 world)
        {
            activeDetail = detail;
            var bounds = bedMesh.bounds;
            float cellX = bounds.size.x / columns, cellZ = bounds.size.z / rows;
            detailCols = Mathf.RoundToInt(detail.width / cellX);
            detailRows = Mathf.RoundToInt(detail.length / cellZ);
            Vector3 origin = transform.InverseTransformPoint(world) - bounds.min;
            var start = new Vector2Int(
                Mathf.Clamp(Mathf.RoundToInt(origin.x / cellX - detailCols * .5f), 0, columns - detailCols),
                Mathf.Clamp(Mathf.RoundToInt(origin.z / cellZ - detailRows * .5f), 0, rows - detailRows));
            if (start == detailStart) return;
            detailStart = start;
            Vector3 centre = transform.TransformPoint(new Vector3(
                bounds.min.x + (start.x + detailCols * .5f) * cellX, 0,
                bounds.min.z + (start.y + detailRows * .5f) * cellZ));
            centre.y = RestHeightAt(centre);
            detail.MoveSedimentDetail(centre);
            UpdateCoarseSurface();
            if (detail.bench) detail.bench.ConfigureFiltering();
        }

        void EnsureCoarseSurface()
        {
            if (coarse) return;
            coarse = Instantiate(bedMesh);
            coarse.name = "Seabed fine sand with contact detail";
            coarse.MarkDynamic();
            GetComponent<MeshFilter>().sharedMesh = coarse;
        }

        void UpdateCoarseSurface()
        {
            EnsureCoarseSurface();
            indices.Clear();
            for (int z = 0; z < rows; z++)
            for (int x = 0; x < columns; x++)
            {
                if (x >= detailStart.x && x < detailStart.x + detailCols &&
                    z >= detailStart.y && z < detailStart.y + detailRows) continue;
                int i = z * (columns + 1) + x, j = i + columns + 1;
                indices.Add(i);
                indices.Add(j);
                indices.Add(i + 1);
                indices.Add(i + 1);
                indices.Add(j);
                indices.Add(j + 1);
            }
            support.sharedMesh = null;
            coarse.SetTriangles(indices, 0, false);
            support.sharedMesh = coarse;
        }

        void OnDestroy()
        {
            if (coarse) Destroy(coarse);
        }
    }
}
