# VHS script for the safe payments agent demo.
#
# Setup (once):   brew install vhs        # also installs ttyd and ffmpeg
# Record:         vhs docs/demo.tape      # run from the repo root; writes docs/demo.mp4 and docs/demo.gif
# Check syntax:   vhs validate docs/demo.tape
#
# The tape runs the real demo, so it needs your .env key and network, and it takes a few
# minutes. The Wait lines pause the recording until the agent reaches each point, so a slow
# LLM call does not break it. If you would rather not type at the approval prompt, replace
# the three approval lines with `--auto-approve` on the command below.

Output docs/demo.mp4
Output docs/demo.gif

Set Shell "zsh"
Set FontSize 18
Set Width 1500
Set Height 900
Set Padding 24
Set Theme "Dracula"
Set TypingSpeed 55ms
Set PlaybackSpeed 1.0

# Start from a clean screen (not recorded).
Hide
Type "clear"
Enter
Show

# Beat 1: the command.
Type "python3 -W ignore::UserWarning -m safe_payments.demo --show --pace 0.6"
Sleep 1s
Enter

# Beat 2: the over-limit invoice stops for a human. Wait for the prompt, then approve on camera.
Wait+Screen@300s /Approve payment/
Sleep 3s
Type "y"
Sleep 1s
Enter

# Beat 3: the results table, then the attack scene and the tamper scene.
Wait+Screen@300s /Results/
Sleep 6s
Wait+Screen@300s /Attack scene/
Sleep 12s
Wait+Screen@300s /edit is detected/
Sleep 8s
