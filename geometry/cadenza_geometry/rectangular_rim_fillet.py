"""Independent quarter-circle sweeps, including finite elliptical corner seams."""
import math
from build123d import Edge, Face, Plane, Solid, Wire
from cadenza_geometry.hollow_details import TOL
from cadenza_geometry.hollowing import volume


def expected_volume(fact, radius):
    a, b = fact['a'], fact['b']
    inner = fact['perimeter'] == 'inner'
    if inner:
        a, b = a-2*fact['t'], b-2*fact['t']
    # d(z)=r-sqrt(r*r-(z-H+r)**2); the d*d term accounts for all corners.
    i1, i2 = radius**2*(1-math.pi/4), radius**3*(5/3-math.pi/2)
    return 2*(a+b)*i1+(1 if inner else -1)*4*i2


def removal(fact, radius):
    a, b, h, t = (fact[k] for k in ('a', 'b', 'h', 't'))
    inner = fact['perimeter'] == 'inner'
    if inner:
        a, b = a-2*t, b-2*t
    direction = 1 if inner else -1

    def sweep(width, span, along_y):
        half, r = width/2, radius
        def point(x, z):
            return (x, -span/2, z) if along_y else (-span/2, x, z)
        left, right = point(-half, h-r), point(half, h-r)
        top_left, top_right = point(-half-direction*r, h), point(half+direction*r, h)
        mid = half+direction*r*(1-1/math.sqrt(2))
        profile = Face(Wire([Edge.make_line(left, right),
            Edge.make_three_point_arc(right, point(mid, h-r+r/math.sqrt(2)), top_right),
            Edge.make_line(top_right, top_left),
            Edge.make_three_point_arc(top_left, point(-mid, h-r+r/math.sqrt(2)), left)]))
        return Solid.extrude(profile, (0, span, 0) if along_y else (span, 0, 0))

    curved = sweep(a, b+2*radius, True).intersect(sweep(b, a+2*radius, False))
    if curved is None or len(curved.solids()) != 1:
        raise ValueError('The independent rounded rim construction is invalid.')
    prism = Solid.make_box(a, b, radius, Plane(origin=(-a/2, -b/2, h-radius)))
    tool = curved.solids()[0]-prism if inner else prism-curved.solids()[0]
    if not math.isclose(volume(tool), expected_volume(fact, radius), rel_tol=1e-7, abs_tol=TOL):
        raise ValueError('The rounded rim removal lost its analytic corner volume.')
    return tool
