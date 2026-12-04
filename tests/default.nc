%
(default.nc - sample helix like a thread around the current position)
(Radius 10 mm, 4 turns, pitch 2 mm per turn = 8 mm down in Z, F800)
(Incremental mode: every coordinate is relative to where the machine stands)
(Needs 10 mm of X travel each side, 8 mm of Z below: machine X 10..90, Z -92 or higher)
G17 G21 G91             (XY plane, millimetres, incremental distances)
G01 X10 F800            (from the centre out to the radius)
G02 X0 Y0 Z-8 I-10 J0 P4 (4 clockwise turns around the start point, 2 mm down per turn)
G01 X-10                (back to the centre axis)
G00 Z8                  (rapid back up to the starting height)
G90                     (back to absolute distances)
M30                     (program end)
%
