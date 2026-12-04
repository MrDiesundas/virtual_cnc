%
(Tool change test: T120 and T60 must be bodies in cnc_cpl.sc)
(Work zero G54 = top centre of the work piece, as in cnc_settings.ini)
(Z+20 keeps both tools above the work piece; no tool length compensation yet)
G90 G21 G17
T120 M6            (12 mm end mill: Z goes up to the change height first)
G0 X-10 Y-10
G0 Z-10
G1 X10 F800       (square 20 x 20)
G1 Y10
G1 X-10
G1 Y-10
T60 M6             (6 mm end mill)
G0 X5 Y0
G0 Z-10
G2 X5 Y0 I-5 J0 F800   (full circle R5)
T120 M6            (back to the 12 mm end mill)
M30
%
