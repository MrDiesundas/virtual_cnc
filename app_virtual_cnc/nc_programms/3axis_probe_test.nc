%
(probe_test.nc - G38.2 probing test with the 3D probe T1)
(Work zero G54 = top centre of the work piece, as in cnc_settings_3axis.ini:)
(  machine X239.2 Y101.062 Z-230.216; work piece 100 x 90 x 80 mm)
(MASSO: G38.2 targets are MACHINE coordinates, the other moves work coordinates)
G90 G21 G17 G54
G53 G0 Z0          (spindle up first: M06 itself does not move the machine)
T1 M6              (3D probe: contact sets on, the probe lamp on F3 shows a touch)
G0 X0 Y0
G0 Z5              (5 mm above the top of the work piece)
G38.2 Z-245 F200   (probe down towards machine Z-245: stops on the top, machine Z-230.216)
G91 G0 Z3          (from where it touched: 3 mm up)
G90
G0 X-60            (beside the work piece: 10 mm left of the left edge at X-50)
G0 Z-3             (3 mm below the top)
G38.2 X205 F200    (towards machine X205: touches the left edge, machine X189.2, at X187.2)
G91 G0 X-3
G90 G0 Z10
G53 G0 Z0
T2 M6              (back to the 12 mm end mill: contact sets off)
M30
%
