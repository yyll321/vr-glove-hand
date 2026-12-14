// Console checks for the dependency-free Unity guide, using synthetic angles.
using System;

static class GlovePinchGuideTests
{
    static long now = 1000000;

    static float[] Frame(float root, float curl, float index = 0)
    {
        var raw = new float[24];
        raw[2] = -root * 60;
        raw[0] = -curl * 50;
        raw[6] = -index * 45;
        return raw;
    }

    static void Hold(GlovePinchGuide guide, float[] frame)
    {
        for (int i = 0; i < 45; i++) guide.Observe("right", now += 20000, frame);
        guide.Record(now);
    }

    static void Check(bool ok, string name)
    {
        if (!ok) throw new Exception(name);
    }

    static void Main()
    {
        var guide = new GlovePinchGuide();
        Hold(guide, Frame(0, 0));
        Hold(guide, Frame(1, 0));
        Hold(guide, Frame(0, 1));
        Hold(guide, Frame(1, 1));
        Check(guide.ThumbReady, "distinct thumb axes");
        guide.Observe("right", now += 20000, Frame(.625f, .375f));
        Check(Math.Abs(guide.Opposition - .625f) < .01f && Math.Abs(guide.Flexion - .375f) < .01f,
              "simultaneous partial axes");
        var hover = Frame(.6f, .5f, .3f);
        var pinch = Frame(.7f, .6f, .55f);
        Hold(guide, hover);
        Hold(guide, hover);
        Check(!guide.Ready && guide.Count == 5 && guide.Error != null, "indistinguishable holds");
        Hold(guide, pinch);
        Hold(guide, Frame(.1f, .8f, .9f));
        Check(guide.Count == 6 && guide.Error != null, "poor repeatability");
        Hold(guide, hover);
        Hold(guide, pinch);
        Check(guide.Ready, "repeatable holds");
        guide.Observe("right", now += 20000, pinch);
        Check(guide.Weight > .99f, "tip pose");
        guide.Observe("wrong", now += 20000, hover);
        guide.Observe("right", now - 40000, hover);
        Check(guide.Weight > .99f && !guide.Fresh(now + 200000), "role and time");
        guide.Observe("right", now += 20000, hover);
        Check(Math.Abs(guide.Weight - .86f) < .01f, "hover");
        guide.Observe("right", now += 20000, Frame(1, 1));
        Check(guide.Weight == 0, "thumb alone");
        var bad = new GlovePinchGuide();
        for (int i = 0; i < 4; i++) Hold(bad, Frame(0, 0));
        Check(!bad.ThumbReady, "saturated thumb must not override the base calibration");
        Console.WriteLine("GlovePinchGuide checks passed");
    }
}
