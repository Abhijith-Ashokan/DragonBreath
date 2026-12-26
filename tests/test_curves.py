"""The graph and original sliders must respect the same controller constraints."""
import unittest
from controller import CPU, GPU, curves
from desktop.plots import adjust, hit_test, point_xy, drag_values, TOP, FOOT

class CurveTests(unittest.TestCase):
    def test_roundtrip(self):
        for w,h in [(745,142),(607,180),(1200,168)]:
            for j,p in enumerate(CPU):
                x,y=point_xy(w,h,j,p)
                self.assertEqual(hit_test(w,h,CPU,x,y),j)
                self.assertIsNone(hit_test(w,h,CPU,x+32,y))
                self.assertEqual(hit_test(w,h,CPU,x+6,y-2),j)

    def test_idle_dead_zone(self):
        self.assertEqual(adjust(CPU,CPU,0,19)[0],0)
        self.assertEqual(adjust(CPU,CPU,0,20)[0],40)
        self.assertEqual(adjust(GPU,GPU,0,26)[0],0)
        self.assertEqual(adjust(GPU,GPU,0,27)[0],53)

    def test_constraints(self):
        for i,row in enumerate((CPU,GPU)):
            for j in range(7):
                for v in range(-20,122):
                    new=adjust(row,row,j,v)
                    curves(CPU,new) if i else curves(new,GPU)
                    self.assertGreaterEqual(new[j],row[j])
                    self.assertEqual(new,sorted(new))

    def test_reversible(self):
        original=list(CPU)
        h=TOP+FOOT+100
        self.assertEqual(drag_values(original,CPU,2,-1000,h),[0,40,100,100,100,100,100])
        self.assertEqual(drag_values(original,CPU,2,0,h),original)
        self.assertEqual(drag_values(original,CPU,2,1000,h),original)
        self.assertEqual(original,list(CPU))

    def test_bidirectional(self):
        raised=adjust(CPU,CPU,0,89)
        self.assertEqual(raised,[89]*7)
        self.assertEqual(adjust(raised,CPU,3,56),[56,56,56,56,89,89,89])

    def test_renderer(self):
        try:
            import cairo
        except ImportError:
            self.skipTest('Needs pycairo')
        from controller import CPU_T,GPU_T
        from desktop.plots import draw_history,draw_curve
        for dark in (True,False):
            for gpu in (True,False):
                surface=cairo.ImageSurface(cairo.FORMAT_ARGB32,720,142)
                context=cairo.Context(surface)
                draw_curve(context,720,142,GPU if gpu else CPU,GPU_T if gpu else CPU_T,gpu,dark,2)
                for data in ([],[0],[2500]*60,[38]*60):
                    draw_history(context,720,36,data,gpu,dark,data==[38]*60)
                self.assertTrue(any(surface.get_data()))
