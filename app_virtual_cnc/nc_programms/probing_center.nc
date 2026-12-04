%
(probing_center.nc - top, then X and Y centre of the work piece with the 3D probe T99)
(Work zero G54 = top centre of the work piece, as in cnc_settings.ini)
(Work piece 100 x 90 x 80 mm: X edges at -50/+50, Y edges at -45/+45, top Z0)
(At the end the GUI shows the top, the X and Y centre and the widths; it does not)
(change G54: set the zero with the probing dialog or the ZERO buttons)
G90 G21 G17
T99 M6             (3D probe: contact sets on)
G0 X0 Y0
G0 Z5              (5 mm above the top)
G38.2 Z-10 F200    (top: touches at Z0)
G91 G0 Z5          (5 mm up from the touch)
G90

(X: left edge, then right edge, 5 mm below the top)
G0 X-60
G0 Z-5
G38.2 X-40 F200    (left edge -50: touches at X-52, the ball radius 2 before it)
G91 G0 X-3
G90 G0 Z5
G0 X60
G0 Z-5
G38.2 X40 F200     (right edge +50: touches at X+52)
G91 G0 X3
G90 G0 Z5

(Y: front edge, then back edge, 5 mm below the top)
G0 X0 Y-55
G0 Z-5
G38.2 Y-35 F200    (front edge -45: touches at Y-47)
G91 G0 Y-3
G90 G0 Z5
G0 Y55
G0 Z-5
G38.2 Y35 F200     (back edge +45: touches at Y+47)
G91 G0 Y3
G90 G0 Z5

G0 X0 Y0           (above the work zero)
T120 M6            (back to the 12 mm end mill: contact sets off)
M30
%
