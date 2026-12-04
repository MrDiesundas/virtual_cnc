%
(probe_test.nc - G38.2 probing test with the 3D probe T99)
(Work zero G54 = top centre of the work piece, as in cnc_settings.ini)
(Work piece 100 x 90 x 80 mm: X edges at -50/+50, Y edges at -45/+45, top Z0)
G90 G21 G17
T99 M6             (3D probe: contact sets on, the probe lamp on F3 shows a touch)
G0 X0 Y0
G0 Z5              (5 mm above the top of the work piece)
G38.2 Z-10 F200    (probe down: stops where the ball touches the top)
G91 G0 Z3          (from where it touched: 3 mm up)
G90
G0 X-60            (beside the work piece: 10 mm left of the left edge at X-50)
G0 Z-3             (3 mm below the top)
G38.2 X-40 F200    (probe towards the left edge: touches at X-52 = edge -50 minus the ball radius 2)
G91 G0 X-3
G90 G0 Z10
T120 M6            (back to the 12 mm end mill: contact sets off)
M30
%
