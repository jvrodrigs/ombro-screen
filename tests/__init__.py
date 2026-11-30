import logging
import os

# Nenhum teste (nem um processo aberto por um teste) procura ou abre uma tela USB de verdade: com esta variável, a
# descoberta das telas não enxerga nenhuma e o transporte real se recusa a existir (tur_usb.py, telas.py).
os.environ["OMBRO_SEM_USB"] = "1"

# Os testes que olham os logs ligam um handler próprio; nos outros, os avisos não poluem a saída.
logging.getLogger("ombro").addHandler(logging.NullHandler())
