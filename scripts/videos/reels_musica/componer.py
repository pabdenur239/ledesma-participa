"""Composiciones propias de Ledesma Participa para Reels (29/12/2026).

Genera por código (MIDI) las camas musicales y cortinas de los Reels y las
renderiza con la soundfont FluidR3 GM (licencia MIT, paquete Debian/Ubuntu
`fluid-soundfont-gm`) usando `fluidsynth`. Todo el material es original:
no hay samples ni pistas de terceros, por eso se puede publicar en Facebook
e Instagram sin licencias pagas ni reclamos de derechos.

Uso (en una máquina con fluidsynth y fluid-soundfont-gm):
    python3 scripts/videos/reels_musica/componer.py motor_noticias/assets_reels/musica

Salida: <nombre>.mp3 (estéreo 44,1 kHz, ~-20 LUFS, con fundidos) por pista.
"""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import pretty_midi

SF2 = "/usr/share/sounds/sf2/FluidR3_GM.sf2"
DRUMS = 9

NOTAS = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7,
         "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}


def acorde(nombre: str, octava: int = 4) -> list:
    """'Am', 'F', 'G7', 'Cmaj7', 'Dm7', 'Esus4' -> alturas MIDI."""
    raiz = nombre[:2] if len(nombre) > 1 and nombre[1] in "#b" else nombre[:1]
    resto = nombre[len(raiz):]
    base = 12 * (octava + 1) + NOTAS[raiz]
    if resto.startswith("maj7"):
        iv = [0, 4, 7, 11]
    elif resto.startswith("m7"):
        iv = [0, 3, 7, 10]
    elif resto.startswith("m"):
        iv = [0, 3, 7]
    elif resto.startswith("sus4"):
        iv = [0, 5, 7]
    elif resto.startswith("add9"):
        iv = [0, 4, 7, 14]
    elif resto.startswith("7"):
        iv = [0, 4, 7, 10]
    else:
        iv = [0, 4, 7]
    return [base + i for i in iv]


class Pieza:
    def __init__(self, bpm: float):
        self.pm = pretty_midi.PrettyMIDI(initial_tempo=bpm)
        self.beat = 60.0 / bpm
        self.inst = {}

    def instrumento(self, clave: str, programa: int, drum: bool = False):
        if clave not in self.inst:
            i = pretty_midi.Instrument(program=programa, is_drum=drum, name=clave)
            self.inst[clave] = i
            self.pm.instruments.append(i)
        return self.inst[clave]

    def nota(self, clave, programa, altura, inicio_beats, dur_beats, vel=80, drum=False):
        i = self.instrumento(clave, programa, drum)
        ini = inicio_beats * self.beat
        i.notes.append(pretty_midi.Note(velocity=max(1, min(127, int(vel))), pitch=int(altura),
                                        start=ini, end=ini + max(0.05, dur_beats * self.beat)))

    def cc(self, clave, programa, numero, valor, inicio_beats, drum=False):
        i = self.instrumento(clave, programa, drum)
        i.control_changes.append(pretty_midi.ControlChange(numero, valor, inicio_beats * self.beat))


def _hum(rng, x, amp=6):
    return x + rng.randint(-amp, amp)


# ---------------------------------------------------------------- camas

def festivo_a(compases=32, seed=1):
    """Fiestas y cultura: marimba, pizzicato, bajo y percusión liviana (G mayor, 112 BPM)."""
    rng = random.Random(seed)
    p = Pieza(112)
    prog = ["G", "D", "Em", "C", "G", "D", "C", "D"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        # marimba en corcheas sincopadas
        patron = [0, 1.5, 2, 3, 3.5]
        for k, t in enumerate(patron):
            p.nota("marimba", 12, notas[(k + c) % len(notas)] + (12 if k == 3 else 0), b0 + t, 0.5, _hum(rng, 72))
        # pizzicato acompaña en negras
        for t in range(4):
            p.nota("pizz", 45, notas[t % len(notas)] - 12, b0 + t, 0.4, _hum(rng, 52))
        # bajo
        raiz = acorde(ch, 2)[0]
        for t, d in ((0, 1.5), (1.5, 0.5), (2, 1), (3, 1)):
            p.nota("bajo", 32, raiz + (7 if t == 3 else 0), b0 + t, d * 0.9, _hum(rng, 78))
        # glockenspiel con motivo cada 4 compases (a partir del 8)
        if c >= 8 and c % 4 == 0:
            mel = acorde(ch, 5)
            for k, t in enumerate((0, 0.5, 1, 2)):
                p.nota("glock", 9, mel[k % len(mel)], b0 + t, 0.5, _hum(rng, 50))
        # percusión: bombo 1 y 3, palmas 2 y 4 desde compás 4, shaker en corcheas
        for t in (0, 2):
            p.nota("bat", 0, 36, b0 + t, 0.25, _hum(rng, 70), drum=True)
        if c >= 4:
            for t in (1, 3):
                p.nota("bat", 0, 39, b0 + t, 0.25, _hum(rng, 55), drum=True)
        for t in range(8):
            p.nota("bat", 0, 70, b0 + t * 0.5, 0.2, _hum(rng, 40 if t % 2 else 55), drum=True)
    return p


def festivo_b(compases=32, seed=2):
    """Fiestas, segunda variante: guitarra criolla, flauta y bombo suave (D mayor, 100 BPM)."""
    rng = random.Random(seed)
    p = Pieza(100)
    prog = ["D", "A", "Bm", "G", "D", "G", "A", "A"]
    melodia = [74, 76, 78, 81, 78, 76, 74, 76, 78, 76, 73, 71, 69, 71, 73, 76]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 3)
        for k, t in enumerate((0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5)):
            p.nota("guitarra", 24, notas[(k * 2) % len(notas)] + (12 if k % 4 == 3 else 0), b0 + t, 0.6, _hum(rng, 64 if k % 2 == 0 else 50))
        raiz = acorde(ch, 2)[0]
        p.nota("bajo", 33, raiz, b0, 1.8, _hum(rng, 76))
        p.nota("bajo", 33, raiz + 7, b0 + 2, 1.8, _hum(rng, 70))
        if 8 <= c < 24 and c % 2 == 0:
            for k in range(4):
                p.nota("flauta", 73, melodia[(c * 2 + k) % len(melodia)], b0 + k * 1.0, 0.9, _hum(rng, 58))
        p.nota("bat", 0, 36, b0, 0.3, _hum(rng, 62), drum=True)
        p.nota("bat", 0, 36, b0 + 2.5, 0.3, _hum(rng, 50), drum=True)
        if c >= 4:
            p.nota("bat", 0, 37, b0 + 1, 0.2, _hum(rng, 45), drum=True)
            p.nota("bat", 0, 37, b0 + 3, 0.2, _hum(rng, 45), drum=True)
        for t in range(8):
            p.nota("bat", 0, 69, b0 + t * 0.5, 0.2, _hum(rng, 35), drum=True)
    return p


def informativo_a(compases=32, seed=3):
    """Resumen diario: cortina periodística moderna (A menor, 120 BPM)."""
    rng = random.Random(seed)
    p = Pieza(120)
    prog = ["Am", "F", "C", "G"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        p.nota("pad", 89, notas[0] - 12, b0, 4, 48)
        for n in notas:
            p.nota("pad", 89, n, b0, 4, 40)
        # piano en arpegio de semicorcheas suaves
        arp = notas + [notas[0] + 12]
        for k in range(16):
            p.nota("piano", 0, arp[k % len(arp)] + (12 if k % 8 >= 4 else 0), b0 + k * 0.25, 0.25, _hum(rng, 44 if k % 4 else 58, 4))
        # bajo sintetizado en corcheas
        raiz = acorde(ch, 2)[0]
        for k in range(8):
            p.nota("bajo", 38, raiz + (12 if k == 6 else 0), b0 + k * 0.5, 0.4, _hum(rng, 70 if k % 2 == 0 else 58))
        # batería: bombo, aro y hi-hat
        for t in (0, 1.5, 2.5):
            p.nota("bat", 0, 36, b0 + t, 0.25, _hum(rng, 72), drum=True)
        if c >= 2:
            for t in (1, 3):
                p.nota("bat", 0, 40, b0 + t, 0.25, _hum(rng, 52), drum=True)
        for k in range(8):
            p.nota("bat", 0, 42, b0 + k * 0.5, 0.2, _hum(rng, 46 if k % 2 else 34), drum=True)
    return p


def informativo_b(compases=32, seed=4):
    """Resumen diario, segunda variante (D menor, 116 BPM): cuerdas en staccato y pulso de sintetizador."""
    rng = random.Random(seed)
    p = Pieza(116)
    prog = ["Dm", "Bb", "F", "C"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        for k in range(8):
            for n in notas[:3]:
                p.nota("cuerdas", 48, n, b0 + k * 0.5, 0.3, _hum(rng, 50 if k % 2 == 0 else 38))
        p.nota("pad", 91, notas[0], b0, 4, 40)
        p.nota("pad", 91, notas[2], b0, 4, 36)
        raiz = acorde(ch, 2)[0]
        for k in range(16):
            p.nota("pulso", 81, raiz + 12, b0 + k * 0.25, 0.18, _hum(rng, 36 if k % 4 else 48, 3))
        p.nota("bajo", 39, raiz, b0, 2, 72)
        p.nota("bajo", 39, raiz, b0 + 2, 1.5, 64)
        p.nota("bajo", 39, raiz + 7, b0 + 3.5, 0.5, 60)
        for t in (0, 2):
            p.nota("bat", 0, 36, b0 + t, 0.25, _hum(rng, 70), drum=True)
        if c >= 2:
            for t in (1, 3):
                p.nota("bat", 0, 38, b0 + t, 0.25, _hum(rng, 46), drum=True)
        for k in range(8):
            p.nota("bat", 0, 42, b0 + k * 0.5, 0.2, _hum(rng, 40), drum=True)
    return p


def neutral_a(compases=24, seed=5):
    """Reclamos vecinales e información general: piano y pad, sin dramatismo (F mayor, 88 BPM)."""
    rng = random.Random(seed)
    p = Pieza(88)
    prog = ["F", "C", "Dm", "Bb"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        for n in notas:
            p.nota("pad", 88, n, b0, 4, 38)
        for k, t in enumerate((0, 1, 2, 3)):
            p.nota("piano", 0, notas[k % len(notas)] + (12 if k == 2 else 0), b0 + t, 1.2, _hum(rng, 46))
        p.nota("bajo", 32, acorde(ch, 2)[0], b0, 3.8, 62)
        if c >= 4:
            for t in (0, 2):
                p.nota("bat", 0, 36, b0 + t, 0.2, _hum(rng, 42), drum=True)
            for k in range(8):
                p.nota("bat", 0, 44, b0 + k * 0.5, 0.2, _hum(rng, 26), drum=True)
    return p


def neutral_b(compases=24, seed=6):
    """Información general, segunda variante (C mayor, 92 BPM): piano eléctrico y bajo."""
    rng = random.Random(seed)
    p = Pieza(92)
    prog = ["C", "Am", "F", "G"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        for t in (0, 1.5, 2.5):
            for n in notas:
                p.nota("ep", 4, n, b0 + t, 0.9, _hum(rng, 40))
        p.nota("pad", 89, notas[0] + 12, b0, 4, 30)
        raiz = acorde(ch, 2)[0]
        p.nota("bajo", 33, raiz, b0, 1.4, 64)
        p.nota("bajo", 33, raiz, b0 + 1.5, 1.0, 56)
        p.nota("bajo", 33, raiz + 7, b0 + 2.5, 1.4, 58)
        if c >= 4:
            p.nota("bat", 0, 36, b0, 0.2, _hum(rng, 44), drum=True)
            p.nota("bat", 0, 37, b0 + 2, 0.2, _hum(rng, 36), drum=True)
            for k in range(8):
                p.nota("bat", 0, 42, b0 + k * 0.5, 0.2, _hum(rng, 24), drum=True)
    return p


def suave_a(compases=20, seed=7):
    """Clima y servicios públicos: música informativa suave (E mayor, 80 BPM)."""
    rng = random.Random(seed)
    p = Pieza(80)
    prog = ["E", "B", "C#m", "A"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        for n in notas:
            p.nota("pad", 92, n, b0, 4, 34)
        for k in range(8):
            p.nota("ep", 4, (notas + [notas[0] + 12])[k % 4], b0 + k * 0.5, 0.6, _hum(rng, 36))
        p.nota("bajo", 33, acorde(ch, 2)[0], b0, 3.8, 54)
    return p


def suave_b(compases=20, seed=8):
    """Clima y servicios, segunda variante (G mayor, 76 BPM): celesta y cuerdas suaves."""
    rng = random.Random(seed)
    p = Pieza(76)
    prog = ["G", "Em", "C", "D"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 4)
        for n in notas:
            p.nota("cuerdas", 49, n - 12, b0, 4, 34)
        for k, t in enumerate((0, 1, 1.5, 2.5, 3)):
            p.nota("celesta", 8, notas[k % len(notas)] + 12, b0 + t, 0.6, _hum(rng, 36))
        p.nota("bajo", 32, acorde(ch, 2)[0], b0, 3.8, 50)
    return p


def tension_a(compases=24, seed=9):
    """Urgentes: tensión moderada, sin alarma (D menor, 100 BPM)."""
    rng = random.Random(seed)
    p = Pieza(100)
    prog = ["Dm", "Dm", "Bb", "A"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        notas = acorde(ch, 3)
        for k in range(8):
            p.nota("ostinato", 48, notas[0] + (12 if k % 4 == 2 else 0), b0 + k * 0.5, 0.35, _hum(rng, 58 if k % 2 == 0 else 46))
        for n in acorde(ch, 4):
            p.nota("pad", 90, n, b0, 4, 34)
        p.nota("bajo", 39, acorde(ch, 2)[0], b0, 1.8, 68)
        p.nota("bajo", 39, acorde(ch, 2)[0], b0 + 2, 1.8, 60)
        p.nota("bat", 0, 36, b0, 0.3, _hum(rng, 64), drum=True)
        p.nota("bat", 0, 36, b0 + 2.5, 0.3, _hum(rng, 50), drum=True)
        if c % 4 == 3:
            p.nota("timbal", 47, acorde(ch, 2)[0] + 12, b0 + 3, 1, 56)
        for k in range(16):
            if c >= 4:
                p.nota("bat", 0, 42, b0 + k * 0.25, 0.1, _hum(rng, 22 if k % 2 else 30), drum=True)
    return p


def tension_b(compases=24, seed=10):
    """Urgentes, segunda variante (E menor, 96 BPM): pulso grave y cuerdas tenidas."""
    rng = random.Random(seed)
    p = Pieza(96)
    prog = ["Em", "C", "Am", "B"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        for n in acorde(ch, 3):
            p.nota("cuerdas", 49, n, b0, 4, 40)
        raiz = acorde(ch, 2)[0]
        for k in range(16):
            p.nota("pulso", 38, raiz + (12 if k % 8 == 7 else 0), b0 + k * 0.25, 0.2, _hum(rng, 52 if k % 4 == 0 else 38))
        p.nota("bat", 0, 36, b0, 0.3, _hum(rng, 60), drum=True)
        p.nota("bat", 0, 36, b0 + 2, 0.3, _hum(rng, 56), drum=True)
        if c >= 4:
            p.nota("bat", 0, 37, b0 + 3.5, 0.2, _hum(rng, 34), drum=True)
    return p


def policial_a(compases=20, seed=11):
    """Policiales: acompañamiento discreto y neutral (A menor, 72 BPM)."""
    rng = random.Random(seed)
    p = Pieza(72)
    prog = ["Am", "F", "Dm", "E"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        for n in acorde(ch, 3):
            p.nota("pad", 95, n, b0, 4, 34)
        notas = acorde(ch, 4)
        for k, t in enumerate((0, 2)):
            p.nota("piano", 0, notas[k], b0 + t, 1.8, _hum(rng, 34))
        p.nota("bajo", 32, acorde(ch, 2)[0], b0, 3.8, 50)
    return p


def policial_b(compases=20, seed=12):
    """Policiales, segunda variante (C menor, 70 BPM): pad oscuro y pulso leve."""
    rng = random.Random(seed)
    p = Pieza(70)
    prog = ["Cm", "Ab", "Fm", "G"]
    for c in range(compases):
        ch = prog[c % len(prog)]
        b0 = c * 4
        for n in acorde(ch, 3):
            p.nota("pad", 89, n, b0, 4, 34)
        raiz = acorde(ch, 2)[0]
        for k in range(4):
            p.nota("pulso", 33, raiz, b0 + k, 0.6, _hum(rng, 44))
        if c % 2 == 1:
            p.nota("piano", 0, acorde(ch, 5)[0], b0 + 3, 1.0, _hum(rng, 26))
    return p


# ---------------------------------------------------------------- cortinas (apertura)

def cortina(tipo: str):
    """Cortina breve de apertura (~2 s): golpe, barrido y acorde final con identidad."""
    tonos = {"informativa": "A", "festiva": "G", "urgente": "D", "sobria": "C"}
    raiz = tonos[tipo]
    p = Pieza(120)
    if tipo == "urgente":
        ac = acorde(raiz + "m", 4)
    elif tipo == "sobria":
        ac = acorde(raiz + "sus4", 4)
    else:
        ac = acorde(raiz + "add9", 4)
    # barrido ascendente
    for k, n in enumerate(ac + [ac[0] + 12, ac[1] + 12]):
        p.nota("barrido", 98 if tipo != "sobria" else 88, n, k * 0.12, 0.6, 50 + k * 6)
    # golpe final
    for n in ac + [ac[0] - 12]:
        p.nota("golpe", 61 if tipo in ("informativa", "festiva") else 48, n, 0.9, 2.4, 78 if tipo != "sobria" else 50)
        p.nota("pad", 89, n, 0.9, 2.8, 46)
    p.nota("timbal", 47, ac[0] - 24, 0.9, 1.5, 70 if tipo != "sobria" else 40)
    if tipo != "sobria":
        p.nota("bat", 0, 49, 0.9, 1.5, 62, drum=True)  # platillo
        p.nota("bat", 0, 36, 0.9, 0.5, 80, drum=True)
    return p


PIEZAS = {
    "festivo_a": festivo_a, "festivo_b": festivo_b,
    "informativo_a": informativo_a, "informativo_b": informativo_b,
    "neutral_a": neutral_a, "neutral_b": neutral_b,
    "suave_a": suave_a, "suave_b": suave_b,
    "tension_a": tension_a, "tension_b": tension_b,
    "policial_a": policial_a, "policial_b": policial_b,
    "cortina_informativa": lambda: cortina("informativa"),
    "cortina_festiva": lambda: cortina("festiva"),
    "cortina_urgente": lambda: cortina("urgente"),
    "cortina_sobria": lambda: cortina("sobria"),
}


def renderizar(pieza: Pieza, salida: Path, es_cortina: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        mid = Path(tmp) / "p.mid"
        wav = Path(tmp) / "p.wav"
        # reverb de sala moderada en todos los canales
        for inst in pieza.pm.instruments:
            inst.control_changes.insert(0, pretty_midi.ControlChange(91, 45 if not inst.is_drum else 25, 0.0))
            inst.control_changes.insert(0, pretty_midi.ControlChange(93, 10, 0.0))
        pieza.pm.write(str(mid))
        subprocess.run(["fluidsynth", "-ni", "-q", "-g", "0.5", "-r", "44100", "-F", str(wav), SF2, str(mid)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dur = pieza.pm.get_end_time() + (1.5 if es_cortina else 2.0)
        fade_out = 0.8 if es_cortina else 2.5
        filtros = (f"atrim=0:{dur:.2f},afade=t=out:st={dur - fade_out:.2f}:d={fade_out},"
                   "highpass=f=35,loudnorm=I=-20:TP=-2:LRA=11")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-af", filtros, "-ar", "44100", "-ac", "2",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(salida)], check=True)


def main(destino: str) -> None:
    out = Path(destino)
    out.mkdir(parents=True, exist_ok=True)
    for nombre, fabrica in PIEZAS.items():
        renderizar(fabrica(), out / f"{nombre}.mp3", nombre.startswith("cortina"))
        print("ok", nombre)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "motor_noticias/assets_reels/musica")
