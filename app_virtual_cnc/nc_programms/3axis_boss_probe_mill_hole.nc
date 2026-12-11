%
(Boss probing of the work piece, then a 20 mm hole, 5 mm deep, with T2)
(Work piece 100 x 90 x 80 mm, top centre near G54 X0 Y0 Z0, e.g. the default)
(G54 or the last part's. MASSO G38.2 targets are MACHINE coordinates.)
(MASSO has no variables, so a program cannot average two touches: X and Y)
(are set from the right and back edge and the nominal size. All four sides)
(are touched: at the end the status line and the probing dialog show the)
(measured centre and width to check it. For a true boss centre of a part of)
(unknown size use the Probing window instead: F3, Outside, centre cell.)
(T2 M6 measures T2 on the tool setter and applies its length: [tool_setter])
(auto_tool_zero = yes in the settings file, MASSO "Enable Auto Tool Zero".)
G90 G21 G17 G94 G54
M5
G53 G0 Z0             (spindle up first: M06 itself does not move the machine)
T1 M6                 (3D probe, ball 4 mm; the probe is not measured)

(--- top face ---)
G0 X0 Y0
G0 Z10
G38.2 Z-260 F200      (down onto the top)
G10 L2.1 P1 Z0        (top = Z0)
G0 Z10

(--- left and right edge: the right one sets X ---)
G0 X-65 Y0
G0 Z-5                (5 mm below the top)
G38.2 X210 F200       (left edge, towards +X)
G0 X-60
G0 Z10
G0 X65
G0 Z-5
G38.2 X268 F200       (right edge, towards -X)
G10 L2.1 P1 X-52      (ball centre 2 mm beyond the edge, the edge 50 right of the centre)
G0 X60
G0 Z10

(--- front and back edge: the back one sets Y ---)
G0 X0 Y-60
G0 Z-5
G38.2 Y80 F200        (front edge, towards +Y)
G0 Y-55
G0 Z10
G0 Y60
G0 Z-5
G38.2 Y122 F200       (back edge, towards -Y)
G10 L2.1 P1 Y-47      (ball radius 2 + 45 to the centre)
G0 Y55
G0 Z10

(--- tool change and Auto Tool Zero ---)
G53 G0 Z0
T2 M6                 (12 mm end mill: measured on the tool setter, length applied)

(--- hole 20 mm, 5 mm deep: helix with the 12 mm end mill, path radius 10 - 6 = 4 ---)
S800 M3
G0 X4 Y0              (start on the path circle)
G0 Z2
G1 Z0 F100
G3 X4 Y0 I-4 J0 Z-1 F150   (1 mm down per turn)
G3 X4 Y0 I-4 J0 Z-2
G3 X4 Y0 I-4 J0 Z-3
G3 X4 Y0 I-4 J0 Z-4
G3 X4 Y0 I-4 J0 Z-5
G3 X4 Y0 I-4 J0       (last turn flat at Z-5: clean bottom and wall)
G1 X0 Y0              (away from the wall)
G0 Z5
M5
G53 G0 Z0
M30
%
