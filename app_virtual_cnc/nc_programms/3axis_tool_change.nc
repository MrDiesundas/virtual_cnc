%
(Tool change test: T2 and T3 must be bodies in cnc_cpl.sc)
(Work zero G54 = top centre of the work piece, as in cnc_settings.ini)
(No tool length offsets: Z is the spindle position, a shorter tool cuts higher)
(M06 does not move the machine: G53 G0 Z0 lifts the spindle before each change)
G90 G21 G17
G53 G0 Z0
T2 M6            (12 mm end mill)
G0 X-10 Y-10
G0 Z-10
G1 X10 F800       (square 20 x 20)
G1 Y10
G1 X-10
G1 Y-10
G53 G0 Z0
T3 M6             (6 mm end mill)
G0 X5 Y0
G0 Z-10
G2 X5 Y0 I-5 J0 F800   (full circle R5)
G53 G0 Z0
T2 M6            (back to the 12 mm end mill)
M30
%
