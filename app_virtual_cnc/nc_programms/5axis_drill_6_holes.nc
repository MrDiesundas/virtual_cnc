%
(drill_6_holes_5axis.nc - the 6 inclined 9.5 mm holes of work_piece_2, drilled from the top)
(Model: nc_machines\optimill_bf20\_optimill_bf20_5axis_cpl.sc, part on the B table)
(Trunnion turned 90 deg on the table, 112.5 mm right of the table centre: A tilts)
(about the machine Y axis, B turns the part about its own axis.)
(The 6 holes lie at 60 deg steps around the part axis, 50 deg from vertical, pointing)
(outwards and down, each with a 12.7 mm counterbore at its upper end. A-50 tilts the)
(part so that one hole is vertical; B turns the next one into the same place. All six)
(holes are then at X-103.186 Y0, counterbore top Z70.919, 9.525 bore Z67.141..51.212.)
(3+2 machining: A and B are only positioned, never moved while cutting.)
(Work zero G54 = crossing of the A and B axes for a 75 mm reference tool, T1 or T2:)
(  machine X351.696 Y74.068 Z-225.216, set by the G10 line below. T4 M6 measures)
(  T4 on the tool setter with Auto Tool Zero and applies its length, 30 mm more.)
(Needs the 5-axis model _optimill_bf20_5axis_cpl.sc open in SolidCraft.)
(Machine position at the holes: X248.51 Y74.07, Z-147.4 at the deepest point.)
(Part top is at most 142.2 mm from the pivot at any A/B: Z150 is clear for turning.)
G90 G21 G17 G94
G10 L2 P1 X351.696 Y74.068 Z-225.216 A0 B0  (G54 = A/B pivot, reference tool)
G53 G0 Z0          (spindle up: M06 does not move the machine)
T4 M6              (9.5 mm drill DIN 338, 60 mm stick-out: measured, length applied)
S1600 M3
G0 Z150             (clear of the part at any A and B)
G0 A-50 B0          (hole 1 vertical)
G0 X-103.186 Y0     (over the hole)

(hole 1: B0)
G0 Z72              (1 mm above the counterbore, in its 12.7 mm bore)
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8            (bore end 51.212 + 118 deg point 2.85 + 0.5)
G0 Z72
G0 Z76

(hole 2: B60)
G0 B60
G0 Z72
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8
G0 Z72
G0 Z76

(hole 3: B120)
G0 B120
G0 Z72
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8
G0 Z72
G0 Z76

(hole 4: B180)
G0 B180
G0 Z72
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8
G0 Z72
G0 Z76

(hole 5: B240)
G0 B240
G0 Z72
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8
G0 Z72
G0 Z76

(hole 6: B300)
G0 B300
G0 Z72
G1 Z62 F520
G0 Z72
G0 Z63
G1 Z55
G0 Z72
G0 Z56
G1 Z47.8
G0 Z72
G0 Z150

M5
G0 X0 Y0 A0 B0            (part upright again)
M30
%
