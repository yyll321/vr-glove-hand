using System.Collections.Generic;
using UnityEngine;

namespace UnderwaterBaseline
{
    // Bounded visual compression of the soft demonstration targets. Physics
    // colliders, rigidbody pose and articulation drives remain provider-owned.
    public sealed class UnderwaterGraspVisualCompliance:MonoBehaviour
    {
        sealed class Entry{public MeshFilter filter;public Mesh original,live;public Vector3[] rest,current;public GameObject proxy;public Renderer originalRenderer;public bool rendererEnabled;public float maximumY;}
        readonly List<Entry> entries=new List<Entry>();UnderwaterGraspTarget target;
        public float MaximumWorldDisplacement {get;private set;}
        public void Apply(UnderwaterGraspTarget item,float load)
        {
            if(item!=target)
            {
                Restore();target=item;if(!item)return;
                foreach(var filter in item.GetComponentsInChildren<MeshFilter>())
                {
                    if(!filter.sharedMesh)continue;
                    if(!filter.sharedMesh.isReadable)
                    {
                        // Imported models often disable CPU mesh access. Put a
                        // visual-only proxy under the existing transform so its
                        // collider and original pose are unaffected by scaling.
                        var originalRenderer=filter.GetComponent<MeshRenderer>();if(!originalRenderer)continue;
                        var proxy=new GameObject("Bounded soft target visual proxy");proxy.layer=filter.gameObject.layer;proxy.transform.SetParent(filter.transform,false);
                        proxy.AddComponent<MeshFilter>().sharedMesh=filter.sharedMesh;var renderer=proxy.AddComponent<MeshRenderer>();
                        renderer.sharedMaterials=originalRenderer.sharedMaterials;renderer.shadowCastingMode=originalRenderer.shadowCastingMode;renderer.receiveShadows=originalRenderer.receiveShadows;
                        entries.Add(new Entry{filter=filter,original=filter.sharedMesh,proxy=proxy,originalRenderer=originalRenderer,rendererEnabled=originalRenderer.enabled,
                            maximumY=Mathf.Max(Mathf.Abs(filter.sharedMesh.bounds.min.y),Mathf.Abs(filter.sharedMesh.bounds.max.y))});
                        originalRenderer.enabled=false;continue;
                    }
                    var mesh=Instantiate(filter.sharedMesh);mesh.MarkDynamic();
                    entries.Add(new Entry{filter=filter,original=filter.sharedMesh,live=mesh,rest=mesh.vertices,current=mesh.vertices});filter.sharedMesh=mesh;
                }
            }
            MaximumWorldDisplacement=0;
            foreach(var entry in entries)
            {
                if(!entry.filter)continue;
                float scale=Mathf.Max(.0001f,entry.filter.transform.TransformVector(Vector3.up).magnitude);
                float maxLocal=.001f/scale;
                if(entry.proxy)
                {
                    float compression=Mathf.Min(.025f,maxLocal/Mathf.Max(.0001f,entry.maximumY))*Mathf.Clamp01(load);
                    entry.proxy.transform.localScale=new Vector3(1,1-compression,1);
                    MaximumWorldDisplacement=Mathf.Max(MaximumWorldDisplacement,compression*entry.maximumY*scale);continue;
                }
                for(int i=0;i<entry.rest.Length;i++)
                {
                    var p=entry.rest[i];float displacement=Mathf.Clamp((p.y-entry.original.bounds.center.y)*.025f*Mathf.Clamp01(load),-maxLocal,maxLocal);
                    entry.current[i]=p-Vector3.up*displacement;MaximumWorldDisplacement=Mathf.Max(MaximumWorldDisplacement,Mathf.Abs(displacement)*scale);
                }
                entry.live.vertices=entry.current;entry.live.RecalculateBounds();entry.live.RecalculateNormals();
            }
        }
        public void Restore()
        {
            foreach(var entry in entries)
            {if(entry.filter && entry.live && entry.filter.sharedMesh==entry.live)entry.filter.sharedMesh=entry.original;if(entry.live)Destroy(entry.live);
             if(entry.proxy)Destroy(entry.proxy);if(entry.originalRenderer)entry.originalRenderer.enabled=entry.rendererEnabled;}
            entries.Clear();target=null;MaximumWorldDisplacement=0;
        }
        void OnDestroy(){Restore();}
    }
}
