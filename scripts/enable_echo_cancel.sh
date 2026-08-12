#!/usr/bin/env bash
# Annulation d'écho acoustique (AEC) pour le barge-in en mode 'vad' (phase 7).
#
# Sans AEC, le micro réentend la voix du robot : la VAD se déclenche sur sa propre
# parole et il se coupe lui-même en boucle. C'est pour ça que `audio_node` n'autorise
# par défaut que le wake word pendant qu'il parle (paramètre `barge_in`).
#
# PulseAudio embarque l'AEC de WebRTC : on crée une paire source/sink filtrée et on en
# fait les périphériques par défaut. À relancer après chaque redémarrage de PulseAudio
# (ou à rendre permanent via ~/.config/pulse/default.pa).
#
# Ensuite seulement :
#   ros2 run robot_perception audio_node --ros-args -p barge_in:=vad
set -euo pipefail

if pactl list short modules | grep -q module-echo-cancel; then
  echo "module-echo-cancel déjà chargé."
else
  pactl load-module module-echo-cancel \
    aec_method=webrtc \
    source_name=robot_mic_aec \
    sink_name=robot_out_aec \
    source_properties=device.description=Robot_Mic_AEC \
    sink_properties=device.description=Robot_Out_AEC \
    aec_args="analog_gain_control=0 digital_gain_control=1 noise_suppression=1"
  echo "module-echo-cancel chargé."
fi

pactl set-default-source robot_mic_aec
pactl set-default-sink robot_out_aec
echo "Périphériques par défaut : robot_mic_aec / robot_out_aec."
echo "Pour revenir en arrière : pactl unload-module module-echo-cancel"
