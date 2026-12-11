%
(Probe each work piece of a series, then drill its centre with T4)
(Work piece 100 x 90 x 80 mm, placed within about 15 mm of the default spot:)
(  top centre at machine X239.2 Y101.062, top at machine Z-230.216 with T1)
(G54 must already be roughly at the top centre, e.g. from the last part.)
(MASSO: G38.2 targets are MACHINE coordinates. G10 L2.1 P1 sets G54 to the)
(current position shifted by the values given: right after a touch it sets)
(the zero from the touch point. No touch = no part: G38.2 stops the program.)
G90 G21 G17 G54
G53 G0 Z0             (spindle up first: M06 itself does not move the machine)
T1 M6                 (3D probe: contact sets on)
G0 X0 Y0              (above the centre of the last part)
G0 Z10
G38.2 Z-260 F200      (top face)
G10 L2.1 P1 Z0        (top = Z0, for the probe)
G0 Z10

G0 X-65 Y0            (beside the left edge)
G0 Z-5                (5 mm below the top)
G38.2 X210 F200       (left edge)
G10 L2.1 P1 X52       (the ball centre is 2 mm before the edge, the edge 50 from the centre)
G0 X-55
G0 Z10

G0 X0 Y-60            (in front of the part)
G0 Z-5
G38.2 Y80 F200        (front edge)
G10 L2.1 P1 Y47       (ball radius 2 + 45 to the centre)
G0 Y-50
G0 Z10

G53 G0 Z0
T4 M6                 (9.5 mm drill: Auto Tool Zero measures it and applies its length)
S1600 M3
G0 X0 Y0
G0 Z5                 (5 mm above the top)
G1 Z-7 F120           (peck 1)
G0 Z2                 (chips out)
G1 Z-14 F120          (peck 2)
G0 Z2
G1 Z-20 F120          (final depth 20 mm)
G0 Z5
M5
G0 Z50
M30
%
