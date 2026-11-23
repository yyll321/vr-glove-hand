using UnityEngine;
namespace UnderwaterBaseline
{
    // Articulation collisions arrive at individual link bodies, not the ROV root.
    public sealed class Wa100ContactRelay:MonoBehaviour
    {
        public Wa100ContactHaptics owner;
        void OnCollisionEnter(Collision collision){Report(collision);}
        void OnCollisionStay(Collision collision){Report(collision);}
        void Report(Collision collision){if(owner){owner.ReportContact(collision.collider);if(UnderwaterActionPerceptionLoop.Instance)UnderwaterActionPerceptionLoop.Instance.ReportCollision(owner,collision);}}
    }
}
