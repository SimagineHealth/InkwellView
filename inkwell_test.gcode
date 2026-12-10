SET_PIN PIN=ink_pressure VALUE=40
SET_PIN PIN=vacuum_select VALUE=off
SET_PIN PIN=t0_select VALUE=on
G4 p2000
SET_PIN PIN=vacuum_select VALUE=on
G4 p3000
SET_PIN PIN=ink_pressure VALUE=0
G4 p1000
SET_PIN PIN=vacuum_select VALUE=off
SET_PIN PIN=t0_select VALUE=off