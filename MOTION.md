# How Reachy Mini Deeplit Robotics moves the robot, and the guardrails

Written 2026-12-08 after the owner saw sudden moves in conversation and the head hit the body. It reviews Pollen's
SDK (resources/reachy_mini at 77e6fbc, the same motion code as the SDK 1.12.0 the app installs) and Pollen's
conversation app (46482a3; the fork's movement code is identical), then describes the motion guard that keeps every
pose inside the guardrails. The robot's own daemon version is not known; the daemon code below is the SDK's.

## What the SDK does with a target

- The app sends `set_target(head 4x4 pose, antennas, body_yaw)` as fire-and-forget JSON over a websocket. The
  daemon applies the latest one in its 50 Hz loop (`daemon/backend/robot/backend.py:70`), so the app's 60-100 Hz is
  halved. Nothing smooths it: no interpolation, speed or acceleration limit in the daemon, and no motor Profile
  Velocity is set in Python (Dynamixel default 0 = unlimited). A far target is a step the servos take at full speed
  (P gain 300 for the head motors, `assets/config/hardware_config.yaml`).
- Before inverse kinematics the daemon blends in two motions of its own (`daemon/backend/abstract.py:430-475`):
  - **face tracking**: `pose = lerp(app pose, aim, weight)`. The aim eases at alpha 0.15 per 50 Hz tick (about
    225 deg/s at the start of a 30 deg turn) and carries a fixed 15 deg nose-down trim. The weight jumps to the
    requested value on the next face seen; weight 0, stop or disable clear the aim at once; at weight 1 the app's
    pose is ignored entirely.
  - **speech sway** ("wobbling"): up to pitch 6.75 deg, yaw 11.25 deg, roll 3.4 deg, x 6.75 mm, y 5.6 mm, z 3.4 mm,
    updated in 50 ms steps and zeroed in one step when playback stops or is interrupted (up to about 13 deg).
- On a Wireless robot the kinematics are analytical and check **no collisions**. The only clamp is yaw: head minus
  body at most 65 deg, body at most 160 deg. Pitch 50 deg or roll 50 deg is solved and sent although it needs about
  85 deg on two head motors whose range ends at 80 deg; there is no pitch, roll or translation limit. The docs' "SDK
  clamps automatically" does not hold here. An unreachable pose (NaN) is refused and the last joint targets hold,
  so the head freezes, then steps to the next reachable pose.
- The head motors' ranges (degrees, in the kinematics' angles: stewart_1-6 in the SDK's robot model, the same as
  `hardware_config.yaml`): -48..+80, -80..+70, -48..+80, -80..+48, -70..+80, -80..+48. Rest is 35.9 deg on each, mid-range. The current-limited control mode exists but no API selects it.

## What Pollen's app adds

- One movement manager calls `set_target` (moves.py), one move at a time: recorded emotions (107 in Pollen's library,
  some at 500-4,000 deg/s, pitch up to 30 deg, z down to -49 mm), dances, speech gestures (an emotion cut to 3 s, one
  on the user's turn and about one per sentence of the reply), tool moves, breathing after 0.3 s of quiet, a settle
  glide while listening. New moves blend in over 0.6 s; a cut move freezes.
- It never checks reachability or limits and never scales amplitude or speed.
- With face tracking on (the chat model's head_tracking tool), it switches the daemon's weight between 0 and 1 at
  every start and end of the robot's speech, and while speaking adds each gesture **on top of** the pose that looks
  at the face (moves.py:602-610): a face 15 deg below plus a 23 deg nod is near 40 deg down with the gesture's own
  downward shift.
- Barge-in freezes the gesture, hands the head back to tracking at weight 1 and zeroes the sway in one step.

## Ranked causes of sudden moves and the head reaching the body

1. Pitch-down and z-down add up with nothing checking them: gesture or emotion (up to 23-30 deg, z -49 mm) on top of
   the face anchor or the tracking trim, plus sway (+6.75 deg). Nothing stops the head at the body.
2. Recordings played at full speed (fixed in 1.5.1 by the speed guard, for the app's part only).
3. Tracking hand-overs: weight 0/1 steps several times per turn, aim cleared at once.
4. Poses beyond the motors' range: frozen, then stepped.
5. Barge-in: gesture frozen, sway zeroed in one step.
6. The speed guard of 1.5.1 limits from its own last command, so after tracking held the head it can step.

## The motion guard (deeplit_robotics/motion_guard.py)

Every pose that reaches the motors goes through the guard, in the app's one control loop:

1. **Guardrails** (AGENTS.md): head pitch and roll within 38 deg, body yaw within 155 deg, head yaw minus body yaw
   within 60 deg; head shift within x, y 20 mm and z -25..+20 mm.
2. **Motors**: the SDK's own inverse kinematics on every target (well under a millisecond); each head motor stays
   1 deg inside its range (Pollen's nods run 1.5-3 deg from the ends; 3.65% of all recorded frames go past them,
   up to 17.6 deg, and 2.8% are unreachable). A pose outside is pulled back toward the last safe one until it fits; it is never sent
   as is and never refused (no freeze and step).
3. **Speed and acceleration**: head turn 180 deg/s and 1,200 deg/s2, shift 300 mm/s and 3,000 mm/s2, body 120 deg/s
   and 600 deg/s2, antennas 600 deg/s and 8,000 deg/s2. Moves start and stop gradually and brake in time to land
   on their target without overshoot. A late tick of the loop allows at most 20 ms of motion.
4. **From where the head is**: on start, after a pause of the loop, or when the measured head pose is more than
   20 deg or 20 mm from the last command (a goto, sleep), the guard starts again from the measured pose.
5. **Face tracking through the guard**: the daemon's detector stays on at a weight of 0.02 (its aim is ignored in
   practice); the guard turns the face it reports into a look-at pose (`look_at_image(..., perform_movement=False)`)
   and blends it in with a weight that ramps over 0.5 s. So tracking obeys the guardrails, has no nose-down trim, and
   never snaps.
6. **Speech sway through the guard**: the daemon's sway is off (`disable_wobbling`); the guard computes the same sway
   (the SDK's `SwayRollRT`) from the audio the app plays and adds it before the guardrails, so it eases out instead of
   stopping in one step.

Pollen's files get hooks only (main.py builds the movement manager on the guarded robot).

## Measured (2026-12-08)

- Tests: every guardrail, the motors' ranges (including poses inside the angle limits but past a motor's end), speed
  and acceleration without overshoot, starting again from the measured pose, face tracking easing in and handing
  back without a snap, the sway following the voice and easing out, five snapping dances and four common nods.
- Pollen's 70 moves the robot can choose (the emotions the gestures and tools use, and every dance), evaluated at
  100 Hz: 3.65% of the recorded frames go past a motor's end (up to 17.6 deg) and 2.8% are unreachable. The common
  nods (yes1, welcoming2, understanding2) hold the head 20 mm up, 1.5-3 deg from a motor's end; the guard lowers the
  head rather than flattening the nod (yes1 sends 22.6 deg of its 22.5).
- The simulator, all 70 moves through the movement loop and the guard: 0 unreachable-pose refusals (24 in 12 moves
  without it); head pitch at most 24.6 deg, roll 32.3 deg; the fastest turn 239 on a method that reads a steady
  180 deg/s turn as about 280.
- Not measurable in the simulator (no camera, no audio): face tracking and the sway, tested only with stand-ins.
