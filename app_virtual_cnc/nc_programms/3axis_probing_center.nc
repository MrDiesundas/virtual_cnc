%
(probing_center.nc - top, then X and Y centre of the work piece with the 3D probe T1)
(Work zero G54 = top centre of the work piece, as in cnc_settings_3axis.ini:)
(  machine X239.2 Y101.062 Z-230.216; work piece 100 x 90 x 80 mm:)
(  X edges at -50/+50, Y edges at -45/+45, top Z0)
(MASSO: G38.2 targets are MACHINE coordinates, the other moves work coordinates)
(At the end the GUI shows the top, the X and Y centre and the widths; it does not)
(change G54: set the zero with the probing window, the ZERO buttons or G10 L2.1)
G90 G21 G17 G54
G53 G0 Z0          (spindle up first: M06 itself does not move the machine)
T1 M6              (3D probe: contact sets on)
G0 X0 Y0
G0 Z5              (5 mm above the top)
G38.2 Z-245 F200   (top: touches at machine Z-230.216 = work Z0)
G91 G0 Z5          (5 mm up from the touch)
G90

(X: left edge, then right edge, 5 mm below the top)
G0 X-60
G0 Z-5
G38.2 X205 F200    (left edge, machine X189.2: touches 2 mm before it, the ball radius)
G91 G0 X-3
G90 G0 Z5
G0 X60
G0 Z-5
G38.2 X275 F200    (right edge, machine X289.2: touches at X291.2)
G91 G0 X3
G90 G0 Z5

(Y: front edge, then back edge, 5 mm below the top)
G0 X0 Y-55
G0 Z-5
G38.2 Y75 F200     (front edge, machine Y56.062: touches at Y54.062)
G91 G0 Y-3
G90 G0 Z5
G0 Y55
G0 Z-5
G38.2 Y125 F200    (back edge, machine Y146.062: touches at Y148.062)
G91 G0 Y3
G90 G0 Z5

G0 X0 Y0           (above the work zero)
G53 G0 Z0
T2 M6              (back to the 12 mm end mill: contact sets off)
M30
%
