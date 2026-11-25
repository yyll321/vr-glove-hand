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

        public float RestHeightAt(Vector3 world)
        {
            if (bedVertices == null) bedVertices = bedMesh.vertices;
            Vector3 p = transform.InverseTransformPoint(world);
            var bounds = bedMesh.bounds;
            float gx = Mathf.Clamp((p.x - bounds.min.x) / bounds.size.x * columns, 0, columns);
            float gz = Mathf.Clamp((p.z - bounds.min.z) / bounds.size.z * rows, 0, rows);
            int x = Mathf.Min(columns - 1, (int)gx), z = Mathf.Min(rows - 1, (int)gz);
            float u = gx - x, v = gz - z;
            int i = z * (columns + 1) + x, j = i + columns + 1;
            // Match the two actual triangles of the coarse quad at its edge.
            float height = u + v <= 1
                ? bedVertices[i].y * (1 - u - v) + bedVertices[i + 1].y * u + bedVertices[j].y * v
                : bedVertices[j + 1].y * (u + v - 1) + bedVertices[j].y * (1 - u) + bedVertices[i + 1].y * (1 - v);
            return transform.position.y + height;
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

        void UpdateCoarseSurface()
        {
            if (!coarse)
            {
                coarse = Instantiate(bedMesh);
                coarse.name = "Seabed fine sand with contact detail";
                coarse.MarkDynamic();
                GetComponent<MeshFilter>().sharedMesh = coarse;
            }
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
