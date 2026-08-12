# Niveaux de priorité de l'ordonnanceur (0 = le plus prioritaire).
# SAFETY est réservé : même en corps virtuel, le pattern doit exister avant le hardware.
uint8 PRIORITY_SAFETY=0
uint8 PRIORITY_USER_INTERRUPT=1
uint8 PRIORITY_USER_TASK=2
uint8 PRIORITY_BACKGROUND=3

string task_id
uint8 priority
string kind    # 'dialogue' | 'background' | 'stop'
string state   # 'queued' | 'generating' | 'speaking' | 'preempted' | 'done'
string text
