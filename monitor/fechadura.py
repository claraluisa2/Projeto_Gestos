#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fechadura gestual - interface Mario-core
Aplicacao separada do monitor_gestos_tempo_real.py. Nao altera nem substitui o monitor.

Protocolo recebido do ESP32:
    D,tempo_ms,d1,d2          (leituras, ~14 Hz: alimentam o grafico de ondas da janela)
    G,gesto,movimento,margem  (resultado de um gesto ao fim da janela de 3 s)

Protocolo enviado ao ESP32 para o LED RGB:
    B  -> Azul     (aguardando gestos / travado)
    Y  -> Amarelo  (gesto parcial registrado)
    G  -> Verde    (senha correta / acesso liberado)
    R  -> Vermelho (senha incorreta / acesso negado)
    O  -> Apagado  (ao fechar o programa)

Ajuste os comandos COMANDO_LED_* abaixo caso seu firmware use outras letras.
"""

import argparse
import math
import os
import random
import threading
import time
import tkinter as tk
from array import array

try:
    import pygame
except ImportError:
    pygame = None

try:
    import serial
except ImportError:
    serial = None


# ---------------------------------------------------------------------------
# CONFIGURACAO
# ---------------------------------------------------------------------------

BAUD_PADRAO = 115200
PORTA_PADRAO = "/dev/ttyACM0"

# A senha gestual fixa do projeto (tupla imutavel: nunca muda durante a execucao).
SENHA = ("O", "L", "I")

# A classe "nenhum" significa que nao ha gesto reconhecido.
CLASSE_NEUTRA = "nenhum"

# Ajuste os nomes abaixo se o firmware enviar outra grafia.
CLASSES_VALIDAS = {"O", "L", "I", CLASSE_NEUTRA}

# ---- Protocolo do LED RGB (ESP32) ------------------------------------------
COMANDO_LED_AGUARDANDO = "B"   # Azul: pronto para receber gestos
COMANDO_LED_PROGRESSO = "Y"    # Amarelo: gesto parcial lido (coloque None se nao usar)
COMANDO_LED_SUCESSO = "G"      # Verde: senha correta
COMANDO_LED_ERRO = "R"         # Vermelho: senha incorreta
COMANDO_LED_OFF = "O"          # Desligado: ao encerrar o programa

# ---- Regras do controlador da senha ----------------------------------------
MARGEM_MIN_PADRAO = 0
INTERVALO_MIN_GESTOS_S = 0.8
TEMPO_NEGADO_S = 3.0
TEMPO_SUCESSO_S = 8.0

# ---- Janela de aquisicao (mesmos parametros do monitor_gestos_tempo_real.py)
JANELA_MS = 3000
PERIODO_MS = 70
DIST_MIN_CM = 2.0
DIST_MAX_CM = 20.0
SEM_LEITURAS_S = 2.0
INTERVALO_UI_MS = 50

# Mario-core: blocos, moedas, ceu vivo e tela retro de ondas.
CORES = {
    "ceu": "#69C9F0",
    "ceu_claro": "#A7E7FF",
    "azul": "#2377D3",
    "azul_escuro": "#174B91",
    "tela_ondas": "#142642",
    "grade_ondas": "#26446E",
    "zona_invalida": "#20395E",
    "sensor_x": "#4CC9F0",
    "sensor_y": "#FFD447",
    "vermelho": "#E83B32",
    "vermelho_escuro": "#A92724",
    "amarelo": "#FFD447",
    "amarelo_escuro": "#D99A16",
    "verde": "#42B649",
    "verde_escuro": "#287B36",
    "marrom": "#8A4D2B",
    "marrom_escuro": "#56301F",
    "creme": "#FFF4D6",
    "branco": "#FFFFFF",
    "texto": "#26364A",
    "cinza": "#64748B",
    "erro": "#C62828",
}

# Aparencia do indicador do LED RGB na interface
ESTADOS_LED = {
    "azul": ("#2F8BFF", "LED: AZUL", COMANDO_LED_AGUARDANDO),
    "amarelo": ("#FFD447", "LED: AMARELO", COMANDO_LED_PROGRESSO),
    "verde": ("#3BE056", "LED: VERDE", COMANDO_LED_SUCESSO),
    "vermelho": ("#FF3B30", "LED: VERMELHO", COMANDO_LED_ERRO),
    "off": ("#64748B", "LED: APAGADO", COMANDO_LED_OFF),
}

# ---- Audio (tudo sintetizado em codigo: nao precisa baixar nada) -----------
VOLUME_MUSICA = 0.30
VOLUME_MUSICA_ABAFADA = 0.08
VOLUME_EFEITOS = 0.90
TAXA_AUDIO = 22050
BPM_MUSICA = 140

MELODIA = [
    # A
    ("E5", 2), ("G5", 1), ("E5", 1), ("D5", 2), ("C5", 2),
    ("C5", 2), ("E5", 1), ("C5", 1), ("B4", 2), ("A4", 2),
    ("A4", 2), ("C5", 1), ("A4", 1), ("G4", 2), ("F4", 2),
    ("G4", 1), ("B4", 1), ("D5", 2), ("G5", 2), (None, 2),
    # B
    ("G5", 2), ("E5", 1), ("G5", 1), ("C6", 2), ("G5", 2),
    ("E5", 1), ("G5", 1), ("B5", 2), ("G5", 2), ("E5", 2),
    ("A5", 2), ("F5", 1), ("A5", 1), ("G5", 2), ("F5", 2),
    ("D5", 1), ("F5", 1), ("D5", 1), ("B4", 1), ("G4", 4),
]
ACORDES = [
    ("C3", "G3"), ("A2", "E3"), ("F2", "C3"), ("G2", "D3"),
    ("C3", "G3"), ("E2", "B2"), ("F2", "C3"), ("G2", "D3"),
]


# ---------------------------------------------------------------------------
# SINTESE DE AUDIO
# ---------------------------------------------------------------------------

def nota_hz(nome):
    """'A4' -> 440.0; aceita sustenido ('F#4')."""
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    resto = nome[1:]
    alteracao = 0
    if resto.startswith("#"):
        alteracao, resto = 1, resto[1:]
    semitons = base[nome[0]] + alteracao + 12 * (int(resto) - 4) - 9
    return 440.0 * 2 ** (semitons / 12)


def tons(sequencia, amplitude=10500, pausa=0.025, taxa=TAXA_AUDIO):
    """Onda quadrada: sequencia = [(frequencia_hz, duracao_s), ...] (0 = silencio)."""
    amostras = array("h")
    for frequencia, duracao in sequencia:
        n = int(taxa * duracao)
        for i in range(n):
            if frequencia > 0:
                t = i / taxa
                envelope = max(0.0, min(1.0, i / 180, (n - i) / 350))
                valor = 1.0 if math.sin(2 * math.pi * frequencia * t) >= 0 else -1.0
                amostras.append(int(amplitude * valor * envelope))
            else:
                amostras.append(0)
        amostras.extend(array("h", [0] * int(taxa * pausa)))
    return amostras


def sintetizar_trilha(taxa=TAXA_AUDIO, bpm=BPM_MUSICA):
    """Gera o loop da trilha (melodia em pulso 25%, baixo triangular e chimbal)."""
    colcheia = 60.0 / bpm / 2
    total_colcheias = sum(d for _, d in MELODIA)
    n_total = int(round(total_colcheias * colcheia * taxa))
    buf = [0.0] * n_total

    def inicio(c):
        return int(round(c * colcheia * taxa))

    c = 0
    for nome, dur in MELODIA:
        a, b = inicio(c), inicio(c + dur)
        if nome:
            passo = nota_hz(nome) / taxa
            fase = 0.0
            n = b - a
            for i in range(n):
                fase += passo
                v = 1.0 if (fase % 1.0) < 0.25 else -1.0
                env = min(1.0, i / 120, (n - i) / 300) * (1.0 - 0.45 * i / n)
                buf[a + i] += 0.20 * v * max(0.0, env)
        c += dur

    c = 0
    for raiz, quinta in ACORDES:
        for nome in (raiz, quinta, raiz, quinta):
            a, b = inicio(c), inicio(c + 2)
            passo = nota_hz(nome) / taxa
            fase = 0.0
            n = b - a
            for i in range(n):
                fase += passo
                v = 4 * abs((fase % 1.0) - 0.5) - 1.0
                env = min(1.0, i / 120, (n - i) / 400)
                buf[a + i] += 0.28 * v * max(0.0, env)
            c += 2

    rng = random.Random(7)
    for c in range(1, total_colcheias, 2):
        a = inicio(c)
        n = int(0.03 * taxa)
        for i in range(n):
            if a + i < n_total:
                buf[a + i] += 0.07 * (rng.random() * 2 - 1) * (1 - i / n)

    pico = max(abs(v) for v in buf) or 1.0
    escala = 0.6 * 32767 / pico
    return array("h", [int(v * escala) for v in buf])


# ---------------------------------------------------------------------------
# JANELA DE ONDAS DOS SENSORES (SINCRONIZADA COM O FIRMWARE DE 3 SEGUNDOS)
# ---------------------------------------------------------------------------

class JanelaOndas:
    """Armazena as leituras D da janela de 3 s em andamento, igual ao monitor.

    - Valores < 0 (leitura invalida / fora da faixa) viram None para abrir
      lacunas na onda em vez de desenhar quedas artificiais.
    - Quando chega a linha G, a janela atual e limpa e uma nova comeca em 0 s.
    - Se o timestamp do ESP32 voltar (reinicio da placa), a janela incompleta e limpa.
    """

    TEMPO_BADGE_RESULTADO_S = 2.2

    def __init__(self):
        self.t = []
        self.d1 = []
        self.d2 = []
        self.t0 = None
        self.t_esp_ultimo = None
        self.chegada = None
        self.ultimo_resultado = None  # (gesto, movimento, margem, instante)

    def limpar_janela_atual(self):
        self.t = []
        self.d1 = []
        self.d2 = []
        self.t0 = None

    def alimentar(self, t_ms, d1, d2, agora):
        self.chegada = agora

        # Detecta reinicio do ESP32 pelo retrocesso do timestamp
        if self.t_esp_ultimo is not None and t_ms < self.t_esp_ultimo:
            self.limpar_janela_atual()
        self.t_esp_ultimo = t_ms

        # Protecao caso o firmware esteja apenas enviando D sem linhas G
        if self.t0 is not None and (t_ms - self.t0) > JANELA_MS * 1.4:
            self.limpar_janela_atual()

        if self.t0 is None:
            self.t0 = t_ms

        self.t.append(t_ms - self.t0)
        self.d1.append(None if d1 < 0 else d1)
        self.d2.append(None if d2 < 0 else d2)

    def encerrar_janela(self, gesto, movimento, margem, agora):
        self.limpar_janela_atual()
        self.ultimo_resultado = (gesto, movimento, margem, agora)

    def sem_dados(self, agora):
        return self.chegada is None or (agora - self.chegada) > SEM_LEITURAS_S

    def tempo_atual_ms(self):
        return self.t[-1] if self.t else 0.0

    def badge_recente(self, agora):
        if self.ultimo_resultado is None:
            return None
        gesto, mov, margem, instante = self.ultimo_resultado
        if agora - instante > self.TEMPO_BADGE_RESULTADO_S:
            return None
        return gesto, mov, margem


# ---------------------------------------------------------------------------
# APLICACAO PRINCIPAL
# ---------------------------------------------------------------------------

class FechaduraMario:
    def __init__(self, root, porta, baud, demo=False, margem_min=MARGEM_MIN_PADRAO,
                 dica=False, ocultar_senha=False, rearme_nenhum=False,
                 musica=None, sem_musica=False):
        self.root = root
        self.porta = porta
        self.baud = baud
        self.demo = demo
        self.margem_min = margem_min
        self.dica = dica
        self.ocultar_senha = ocultar_senha
        self.rearme_nenhum = rearme_nenhum
        self.relogio = time.monotonic

        self.parar = threading.Event()
        self.fila_eventos = []
        self.lock_fila = threading.Lock()
        self.serial_obj = None

        self.janela = JanelaOndas()
        self._id_reinicio = None
        self._estado_visual_ondas = None
        self.cor_led = "azul"

        # Estado do modo demonstracao (janelas continuas de 3 s)
        self._demo_t = 0
        self._demo_inicio_janela = 0
        self._demo_gesto_atual = None
        self._demo_proximo_gesto = None

        self.sequencia = []
        self.aguardando_rearme = False
        self.t_ultimo_gesto = -1e9
        self.ultimo_gesto = None
        self.ultimo_movimento = False
        self.margem = None
        self.total_recebido = 0
        self.estado = "aguardando"
        self.mensagem = "Observe as ondas acima e faça o primeiro gesto!"
        self.cor_mensagem = CORES["texto"]
        self.fechado = False

        self.audio_disponivel = False
        self.som_ligado = not sem_musica
        self.musica_snd = None
        self._musica_buffer = None
        self._musica_arquivo = False
        self._sfx = {}
        if pygame is not None:
            try:
                pygame.mixer.init(frequency=TAXA_AUDIO, size=-16, channels=1)
                self.audio_disponivel = True
            except Exception:
                self.audio_disponivel = False

        self._montar_janela()
        self._desenhar()
        self._preparar_audio(musica)

        if self.demo:
            self.status = "MODO DEMONSTRAÇÃO — janelas de 3 s simuladas"
            self._atualizar_status()
            self.root.after(PERIODO_MS, self._tick_demo)
        else:
            self.status = f"Conectando em {self.porta}..."
            self._atualizar_status()
            self.thread = threading.Thread(
                target=self._thread_serial, daemon=True
            )
            self.thread.start()

        self.root.after(INTERVALO_UI_MS, self._processar_fila)
        self.root.protocol("WM_DELETE_WINDOW", self.fechar)

    # -----------------------------------------------------------------------
    # INTERFACE
    # -----------------------------------------------------------------------

    def _montar_janela(self):
        self.root.title("Super Gesture Bros. | Fechadura gestual")
        self.root.geometry("1040x780")
        self.root.minsize(880, 700)
        self.root.configure(bg=CORES["ceu"])

        topo = tk.Frame(self.root, bg=CORES["azul_escuro"], height=74)
        topo.pack(fill="x")
        topo.pack_propagate(False)

        tk.Label(
            topo, text="★ SUPER GESTURE BROS. ★",
            bg=CORES["azul_escuro"], fg=CORES["amarelo"],
            font=("DejaVu Sans", 20, "bold")
        ).pack(pady=(10, 0))

        tk.Label(
            topo, text="UMA SENHA • TRÊS GESTOS • SINALIZAÇÃO LED RGB",
            bg=CORES["azul_escuro"], fg=CORES["branco"],
            font=("DejaVu Sans", 9, "bold")
        ).pack()

        self.canvas = tk.Canvas(
            self.root, bg=CORES["ceu"], highlightthickness=0
        )
        self.canvas.pack(fill="both", expand=True, padx=18, pady=(10, 4))
        self.canvas.bind("<Configure>", lambda _e: self._desenhar())

        rodape = tk.Frame(self.root, bg=CORES["azul_escuro"], height=48)
        rodape.pack(fill="x", side="bottom")
        rodape.pack_propagate(False)

        self.status_label = tk.Label(
            rodape, text="", bg=CORES["azul_escuro"],
            fg=CORES["branco"], font=("DejaVu Sans", 9)
        )
        self.status_label.pack(side="left", padx=14, pady=12)

        botoes = tk.Frame(rodape, bg=CORES["azul_escuro"])
        botoes.pack(side="right", padx=10)

        self.botao_som = tk.Button(
            botoes, text="", command=self.alternar_som,
            bg=CORES["verde"], fg=CORES["branco"],
            activebackground=CORES["verde_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        )
        self.botao_som.pack(side="left", padx=4)
        self._atualizar_botao_som()

        tk.Button(
            botoes, text="REINICIAR", command=self.reiniciar,
            bg=CORES["amarelo"], fg=CORES["texto"],
            activebackground=CORES["amarelo_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        ).pack(side="left", padx=4)

        tk.Button(
            botoes, text="SAIR", command=self.fechar,
            bg=CORES["vermelho"], fg=CORES["branco"],
            activebackground=CORES["vermelho_escuro"],
            relief="flat", font=("DejaVu Sans", 9, "bold"),
            padx=12, pady=5
        ).pack(side="left", padx=4)

    def _bloco(self, x, y, tamanho, cor, contorno=None):
        self.canvas.create_rectangle(
            x, y, x + tamanho, y + tamanho,
            fill=cor, outline=contorno or cor, width=2
        )

    def _desenhar_cenario(self, largura, altura):
        c = self.canvas
        for x, y in [(36, 92), (largura - 150, 108)]:
            for dx, dy in [(20, 0), (0, 18), (20, 18), (40, 18), (60, 18)]:
                self._bloco(x + dx, y + dy, 20, CORES["branco"])

        y_chao = altura - 48
        c.create_rectangle(
            0, y_chao, largura, altura,
            fill=CORES["verde"], outline=CORES["verde"]
        )
        for x in range(0, largura, 42):
            c.create_rectangle(
                x, y_chao + 9, x + 40, altura,
                fill=CORES["verde_escuro"], outline=CORES["verde_escuro"]
            )
            c.create_rectangle(
                x + 3, y_chao + 3, x + 38, y_chao + 8,
                fill=CORES["amarelo"], outline=CORES["amarelo"]
            )

        if largura >= 860:
            for x, y in [(34, altura * 0.56), (largura - 78, altura * 0.46)]:
                self._bloco(x, y, 40, CORES["amarelo"], CORES["amarelo_escuro"])
                c.create_text(
                    x + 20, y + 20, text="?",
                    fill=CORES["marrom"], font=("DejaVu Sans", 20, "bold")
                )

    def _desenhar_ondas(self, cx, largura):
        """Painel de ondas em tempo real da janela de 3 s, em estetica Mario-core."""
        c = self.canvas
        agora = self.relogio()
        sem_dados = self.janela.sem_dados(agora)

        w = min(largura - 80, 680)
        x0, x1 = cx - w / 2, cx + w / 2
        y0, y1 = 36, 178

        c.create_rectangle(
            x0, y0, x1, y1,
            fill=CORES["tela_ondas"], outline=CORES["azul_escuro"], width=4
        )
        hdr_h = 26
        c.create_rectangle(
            x0, y0, x1, y0 + hdr_h,
            fill=CORES["azul_escuro"], outline=CORES["azul_escuro"]
        )

        t_atual_ms = self.janela.tempo_atual_ms()
        if sem_dados:
            titulo = "SEM LEITURAS DOS SENSORES — confira o ESP32"
            cor_titulo = "#FF8A80"
        else:
            titulo = (
                f"JANELA DE TEMPO:  {t_atual_ms / 1000:.1f} / "
                f"{JANELA_MS / 1000:.1f} s"
            )
            cor_titulo = CORES["amarelo"]

        c.create_text(
            x0 + 12, y0 + hdr_h / 2, anchor="w",
            text=titulo, fill=cor_titulo,
            font=("DejaVu Sans", 9, "bold")
        )

        c.create_text(
            x1 - 12, y0 + hdr_h / 2, anchor="e",
            text="● Sensor Y (d2)", fill=CORES["sensor_y"],
            font=("DejaVu Sans", 8, "bold")
        )
        c.create_text(
            x1 - 118, y0 + hdr_h / 2, anchor="e",
            text="● Sensor X (d1)", fill=CORES["sensor_x"],
            font=("DejaVu Sans", 8, "bold")
        )

        px0, px1 = x0 + 38, x1 - 14
        py0, py1 = y0 + hdr_h + 8, y1 - 24
        y_max_cm = DIST_MAX_CM + 2.0

        def map_x(t_ms):
            frac = max(0.0, min(t_ms / JANELA_MS, 1.0))
            return px0 + frac * (px1 - px0)

        def map_y(dist_cm):
            frac = max(0.0, min(dist_cm / y_max_cm, 1.0))
            return py1 - frac * (py1 - py0)

        # Faixa abaixo da distancia minima valida (0 a 2 cm)
        c.create_rectangle(
            px0, map_y(DIST_MIN_CM), px1, py1,
            fill=CORES["zona_invalida"], outline=""
        )

        # Grade horizontal (2, 10, 20 cm)
        for cm, tracejado in ((DIST_MIN_CM, False), (10.0, False), (DIST_MAX_CM, True)):
            yy = map_y(cm)
            c.create_line(
                px0, yy, px1, yy,
                fill=CORES["amarelo_escuro"] if tracejado else CORES["grade_ondas"],
                width=1, dash=(4, 4) if tracejado else ()
            )
            c.create_text(
                px0 - 6, yy, anchor="e", text=f"{int(cm)}",
                fill="#9FB8DC", font=("DejaVu Sans", 7)
            )

        c.create_text(
            x0 + 10, (py0 + py1) / 2, text="cm",
            fill="#9FB8DC", font=("DejaVu Sans", 7)
        )

        # Grade vertical (0, 1, 2, 3 s)
        for seg in (0, 1, 2, 3):
            xx = map_x(seg * 1000)
            c.create_line(
                xx, py0, xx, py1,
                fill=CORES["grade_ondas"], width=1, dash=(2, 4)
            )

        def desenhar_onda(tempos, valores, cor):
            segmento = []
            for t_ms, v in zip(tempos, valores):
                if v is None:
                    if len(segmento) >= 4:
                        c.create_line(*segmento, fill=cor, width=2.5)
                    segmento = []
                    continue
                x = map_x(t_ms)
                y = map_y(v)
                segmento.extend((x, y))
                c.create_oval(
                    x - 2.3, y - 2.3, x + 2.3, y + 2.3,
                    fill=cor, outline=cor
                )
            if len(segmento) >= 4:
                c.create_line(*segmento, fill=cor, width=2.5)

        if not sem_dados and self.janela.t:
            desenhar_onda(self.janela.t, self.janela.d1, CORES["sensor_x"])
            desenhar_onda(self.janela.t, self.janela.d2, CORES["sensor_y"])
            x_cur = map_x(t_atual_ms)
            c.create_line(
                x_cur, py0, x_cur, py1,
                fill=CORES["branco"], width=1.5, dash=(3, 2)
            )
        elif sem_dados:
            c.create_text(
                (px0 + px1) / 2, (py0 + py1) / 2,
                text="Aguardando ondas dos sensores (d1 e d2)...",
                fill="#9FB8DC", font=("DejaVu Sans", 9, "bold")
            )

        badge = self.janela.badge_recente(agora)
        if badge is not None:
            g_ult, mov_ult, _mg_ult = badge
            reconhecido = mov_ult and g_ult != CLASSE_NEUTRA
            cor_b = CORES["verde"] if reconhecido else CORES["cinza"]
            txt_b = (
                f"Janela anterior: {g_ult}"
                if reconhecido else "Janela anterior: sem gesto"
            )
            c.create_rectangle(
                px0 + 6, py0 + 4, px0 + 188, py0 + 22,
                fill=cor_b, outline=CORES["branco"], width=1
            )
            c.create_text(
                px0 + 97, py0 + 13, text=txt_b,
                fill=CORES["branco"], font=("DejaVu Sans", 8, "bold")
            )

        # Barra de progresso da janela de 3 segundos
        by0, by1 = y1 - 15, y1 - 7
        c.create_rectangle(
            px0, by0, px1, by1,
            fill="#223B61", outline=CORES["azul_escuro"], width=1
        )
        if not sem_dados and t_atual_ms > 0:
            cor_barra = (
                CORES["amarelo"] if t_atual_ms >= JANELA_MS * 0.8
                else CORES["verde"]
            )
            c.create_rectangle(
                px0, by0, map_x(t_atual_ms), by1,
                fill=cor_barra, outline=""
            )
        for seg in (0, 1, 2, 3):
            xx = map_x(seg * 1000)
            c.create_text(
                xx, y1 - 1, anchor="s", text=f"{seg}s",
                fill="#9FB8DC", font=("DejaVu Sans", 7)
            )

    def _desenhar_cadeado(self, centro_x, centro_y, aberto=False):
        c = self.canvas
        if aberto:
            c.create_line(
                centro_x - 20, centro_y - 12,
                centro_x - 20, centro_y - 40,
                centro_x - 2, centro_y - 52,
                centro_x + 14, centro_y - 40,
                fill=CORES["marrom_escuro"], width=10,
                capstyle="projecting", joinstyle="miter"
            )
        else:
            c.create_line(
                centro_x - 20, centro_y - 12,
                centro_x - 20, centro_y - 40,
                centro_x, centro_y - 54,
                centro_x + 20, centro_y - 40,
                centro_x + 20, centro_y - 12,
                fill=CORES["marrom_escuro"], width=10,
                capstyle="projecting", joinstyle="miter"
            )

        c.create_rectangle(
            centro_x - 42, centro_y - 16,
            centro_x + 42, centro_y + 42,
            fill=CORES["amarelo"], outline=CORES["amarelo_escuro"],
            width=4
        )
        c.create_oval(
            centro_x - 7, centro_y + 2,
            centro_x + 7, centro_y + 16,
            fill=CORES["marrom"], outline=CORES["marrom"]
        )
        c.create_rectangle(
            centro_x - 4, centro_y + 12,
            centro_x + 4, centro_y + 28,
            fill=CORES["marrom"], outline=CORES["marrom"]
        )

    def _desenhar(self):
        if not hasattr(self, "canvas"):
            return

        c = self.canvas
        c.delete("all")
        largura = max(c.winfo_width(), 640)
        altura = max(c.winfo_height(), 520)
        cx = largura / 2

        self._desenhar_cenario(largura, altura)

        c.create_text(
            cx, 18, text="FASE 1-1: A PORTA SECRETA",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 13, "bold")
        )

        # Painel de ondas da janela de 3 segundos
        self._desenhar_ondas(cx, largura)

        # Cartao principal centralizado
        card_w = min(largura - 80, 680)
        card_h = 286
        espaco_top = 188
        espaco_bot = altura - 96
        card_top = max(espaco_top, (espaco_top + espaco_bot - card_h) / 2)
        card_bot = card_top + card_h
        card_x0, card_x1 = cx - card_w / 2, cx + card_w / 2

        c.create_rectangle(
            card_x0, card_top, card_x1, card_bot,
            fill=CORES["creme"], outline=CORES["azul_escuro"], width=5
        )

        aberto = self.estado == "sucesso"
        negado = self.estado == "negado"

        # Barra superior do cartao: moedas, senha fixa e indicador do LED RGB
        y_barra = card_top + 22
        for i in range(len(SENHA)):
            mx = card_x0 + 28 + i * 32
            cor_moeda = CORES["amarelo"] if i < len(self.sequencia) else "#D6DCE4"
            c.create_oval(
                mx - 11, y_barra - 11, mx + 11, y_barra + 11,
                fill=cor_moeda, outline=CORES["amarelo_escuro"], width=2
            )
            c.create_text(
                mx, y_barra, text="$", fill=CORES["marrom"],
                font=("DejaVu Sans", 9, "bold")
            )

        # Selo da senha fixa (nunca muda durante os testes)
        texto_senha = (
            "SENHA FIXA: OCULTA"
            if self.ocultar_senha
            else f"SENHA FIXA:  {' · '.join(SENHA)}"
        )
        c.create_rectangle(
            cx - 98, y_barra - 13, cx + 98, y_barra + 13,
            fill=CORES["branco"], outline=CORES["azul_escuro"], width=2
        )
        c.create_text(
            cx, y_barra, text=texto_senha,
            fill=CORES["azul_escuro"], font=("DejaVu Sans", 9, "bold")
        )

        # Indicador visual do LED RGB
        cor_hex_led, texto_led, _cmd = ESTADOS_LED.get(
            self.cor_led, ESTADOS_LED["azul"]
        )
        c.create_rectangle(
            card_x1 - 154, y_barra - 13, card_x1 - 14, y_barra + 13,
            fill=CORES["tela_ondas"], outline=CORES["azul_escuro"], width=2
        )
        c.create_oval(
            card_x1 - 144, y_barra - 6, card_x1 - 132, y_barra + 6,
            fill=cor_hex_led, outline=CORES["branco"], width=1.5
        )
        c.create_text(
            card_x1 - 76, y_barra, text=texto_led,
            fill=CORES["branco"], font=("DejaVu Sans", 8, "bold")
        )

        # Cadeado
        self._desenhar_cadeado(cx, card_top + 92, aberto=aberto)

        # Faixa de status / veredito
        if aberto or negado:
            cor_faixa = CORES["verde"] if aberto else CORES["erro"]
            c.create_rectangle(
                card_x0 + 26, card_top + 142, card_x1 - 26, card_top + 194,
                fill=cor_faixa, outline=CORES["azul_escuro"], width=3
            )
            c.create_text(
                cx, card_top + 160,
                text=(
                    "✓ SENHA CORRETA — LED VERDE ACESO!"
                    if aberto else "✗ SENHA INCORRETA — LED VERMELHO!"
                ),
                fill=CORES["branco"], font=("DejaVu Sans", 13, "bold")
            )
            lido = " · ".join(self.sequencia)
            c.create_text(
                cx, card_top + 181,
                text=(
                    f"Gestos lidos: {lido}"
                    if aberto else f"Gestos lidos: {lido}   (acesso negado)"
                ),
                fill=CORES["branco"], font=("DejaVu Sans", 9, "bold")
            )
        else:
            c.create_text(
                cx, card_top + 157, text="FAÇA A SEQUÊNCIA DE GESTOS",
                fill=CORES["azul_escuro"], font=("DejaVu Sans", 15, "bold")
            )
            c.create_text(
                cx, card_top + 179,
                text="Desenhe cada gesto dentro de uma janela de 3 segundos.",
                fill=CORES["texto"], font=("DejaVu Sans", 9)
            )

        # Slots dos 3 gestos: etiqueta fixa da senha acima + bloco do gesto lido abaixo
        espacamento = 128
        inicio = cx - espacamento * (len(SENHA) - 1) / 2
        y_etiqueta = card_top + 206
        y_bloco_top = card_top + 218
        y_bloco_bot = card_top + 272

        for i, letra_esperada in enumerate(SENHA):
            x = inicio + i * espacamento
            lido = self.sequencia[i] if i < len(self.sequencia) else None

            etiqueta = (
                f"{i + 1}º GESTO"
                if self.ocultar_senha
                else f"{i + 1}º · ESPERADO: {letra_esperada}"
            )
            c.create_text(
                x, y_etiqueta, text=etiqueta,
                fill=CORES["azul_escuro"], font=("DejaVu Sans", 8, "bold")
            )

            if lido is None:
                cor = CORES["branco"]
                texto = "?"
                cor_texto = CORES["cinza"]
                borda = (
                    CORES["amarelo_escuro"]
                    if i == len(self.sequencia)
                    else CORES["azul_escuro"]
                )
                largura_borda = 4 if i == len(self.sequencia) else 2
            else:
                texto = lido
                cor_texto = CORES["branco"]
                borda = CORES["azul_escuro"]
                largura_borda = 3
                if aberto or negado or self.dica:
                    cor = CORES["verde"] if lido == letra_esperada else CORES["erro"]
                else:
                    cor = CORES["azul"]

            c.create_rectangle(
                x - 36, y_bloco_top, x + 36, y_bloco_bot,
                fill=cor, outline=borda, width=largura_borda
            )
            c.create_text(
                x, (y_bloco_top + y_bloco_bot) / 2, text=texto, fill=cor_texto,
                font=("DejaVu Sans", 21, "bold")
            )

        c.create_text(
            cx, altura - 80, text=self.mensagem,
            fill=self.cor_mensagem,
            font=("DejaVu Sans", 11, "bold")
        )

        gesto_texto = self.ultimo_gesto if self.ultimo_gesto else "—"
        margem_texto = f" (margem {self.margem})" if self.margem is not None else ""
        c.create_text(
            cx, altura - 58,
            text=f"Último reconhecimento: {gesto_texto}{margem_texto}",
            fill=CORES["azul_escuro"],
            font=("DejaVu Sans", 9)
        )

    def _atualizar_status(self):
        if hasattr(self, "status_label"):
            self.status_label.configure(text=self.status)

    def _atualizar_botao_som(self):
        if hasattr(self, "botao_som"):
            self.botao_som.configure(
                text="SOM: LIGADO" if self.som_ligado else "SOM: DESLIGADO",
                bg=CORES["verde"] if self.som_ligado else CORES["cinza"]
            )

    # -----------------------------------------------------------------------
    # SERIAL
    # -----------------------------------------------------------------------

    def _adicionar_evento(self, evento):
        with self.lock_fila:
            self.fila_eventos.append(evento)

    def _thread_serial(self):
        while not self.parar.is_set():
            try:
                with serial.Serial(
                    self.porta, self.baud, timeout=1,
                    write_timeout=1
                ) as ser:
                    self.serial_obj = ser
                    self._adicionar_evento(("conectado", f"Conectado: {self.porta}"))
                    while not self.parar.is_set():
                        bruto = ser.readline()
                        if not bruto:
                            continue
                        linha = bruto.decode("utf-8", errors="ignore").strip()
                        if linha:
                            self._interpretar_linha(linha)
            except Exception as erro:
                self.serial_obj = None
                self._adicionar_evento(("status", f"Sem conexão: {erro}"))
                time.sleep(1)

    def _interpretar_linha(self, linha):
        partes = linha.split(",")

        if len(partes) == 4 and partes[0] == "D":
            try:
                self._adicionar_evento(
                    ("leitura", float(partes[1]), float(partes[2]), float(partes[3]))
                )
            except ValueError:
                pass
            return

        if len(partes) == 4 and partes[0] == "G":
            gesto = partes[1].strip()
            movimento = partes[2].strip() == "1"
            try:
                margem = int(partes[3])
            except ValueError:
                margem = 0

            if gesto in CLASSES_VALIDAS:
                self._adicionar_evento(
                    ("gesto", gesto, movimento, margem)
                )

    def _processar_fila(self):
        eventos = []
        with self.lock_fila:
            eventos, self.fila_eventos = self.fila_eventos, []

        precisa_redesenhar = False
        agora = self.relogio()

        for evento in eventos:
            if evento[0] == "conectado":
                self.status = evento[1]
                self._atualizar_status()
                self._definir_led(self.cor_led)
            elif evento[0] == "status":
                self.status = evento[1]
                self._atualizar_status()
            elif evento[0] == "leitura":
                self.janela.alimentar(evento[1], evento[2], evento[3], agora)
                precisa_redesenhar = True
            elif evento[0] == "gesto":
                self._receber_gesto(evento[1], evento[2], evento[3])
                precisa_redesenhar = True

        if self._musica_buffer is not None and self.musica_snd is None:
            self._iniciar_musica_sintetizada()

        estado_ondas = (
            self.janela.sem_dados(agora),
            self.janela.badge_recente(agora) is not None,
        )
        if estado_ondas != self._estado_visual_ondas:
            self._estado_visual_ondas = estado_ondas
            precisa_redesenhar = True

        if precisa_redesenhar:
            self._desenhar()

        if not self.fechado:
            self.root.after(INTERVALO_UI_MS, self._processar_fila)

    # -----------------------------------------------------------------------
    # AUDIO
    # -----------------------------------------------------------------------

    def _preparar_audio(self, musica):
        if not self.audio_disponivel:
            return
        try:
            self._sfx["bip"] = pygame.mixer.Sound(
                buffer=tons([(880, 0.05), (1175, 0.07)], amplitude=8000).tobytes())
            self._sfx["erro"] = pygame.mixer.Sound(
                buffer=tons([(311, 0.16), (233, 0.16), (156, 0.30)], amplitude=9000).tobytes())
            self._sfx["vinheta"] = pygame.mixer.Sound(
                buffer=tons([(f, 0.115) for f in (659, 784, 988, 1319, 1047, 1319)]).tobytes())
        except Exception:
            self._sfx = {}

        if musica:
            try:
                pygame.mixer.music.load(musica)
                pygame.mixer.music.set_volume(VOLUME_MUSICA if self.som_ligado else 0.0)
                pygame.mixer.music.play(-1)
                self._musica_arquivo = True
                return
            except Exception as erro:
                self.mensagem = f"Não consegui tocar '{os.path.basename(musica)}': {erro}"
        threading.Thread(target=self._gerar_musica, daemon=True).start()

    def _gerar_musica(self):
        try:
            self._musica_buffer = sintetizar_trilha()
        except Exception:
            self._musica_buffer = None

    def _iniciar_musica_sintetizada(self):
        try:
            self.musica_snd = pygame.mixer.Sound(buffer=self._musica_buffer.tobytes())
            self.musica_snd.set_volume(VOLUME_MUSICA if self.som_ligado else 0.0)
            self.musica_snd.play(loops=-1)
        except Exception:
            self.musica_snd = False

    def _volume_musica(self, volume):
        if not self.audio_disponivel:
            return
        volume = volume if self.som_ligado else 0.0
        try:
            if self._musica_arquivo:
                pygame.mixer.music.set_volume(volume)
            elif self.musica_snd:
                self.musica_snd.set_volume(volume)
        except Exception:
            pass

    def _tocar(self, nome):
        if not self.som_ligado:
            return
        som = self._sfx.get(nome)
        if som is not None:
            try:
                som.set_volume(VOLUME_EFEITOS)
                som.play()
                return
            except Exception:
                pass
        if nome in ("erro", "vinheta"):
            try:
                self.root.bell()
            except tk.TclError:
                pass

    def alternar_som(self):
        self.som_ligado = not self.som_ligado
        self._volume_musica(VOLUME_MUSICA)
        self._atualizar_botao_som()

    def _tocar_vinheta(self):
        self._volume_musica(VOLUME_MUSICA_ABAFADA)
        self.root.after(2800, lambda: self._volume_musica(VOLUME_MUSICA))
        self._tocar("vinheta")

    # -----------------------------------------------------------------------
    # LOGICA DA SENHA E CONTROLE DO LED RGB
    # -----------------------------------------------------------------------

    def _definir_led(self, cor_nome):
        """Atualiza o indicador visual e envia o comando do LED RGB ao ESP32."""
        self.cor_led = cor_nome
        _hex, rotulo, comando = ESTADOS_LED.get(cor_nome, ESTADOS_LED["azul"])
        if not comando:
            return

        if self.demo:
            self.status = f"DEMO: comando '{comando}' enviado ao ESP32 ({rotulo})."
            self._atualizar_status()
            return

        ser = self.serial_obj
        if ser is None or not ser.is_open:
            return

        try:
            ser.write(f"{comando}\n".encode("ascii"))
            ser.flush()
            self.status = f"Comando '{comando}' enviado ao ESP32 ({rotulo})."
        except Exception as erro:
            self.status = f"Falha ao enviar comando do LED RGB: {erro}"

        self._atualizar_status()

    def _receber_gesto(self, gesto, movimento, margem):
        agora = self.relogio()
        self.total_recebido += 1
        self.ultimo_gesto = gesto
        self.ultimo_movimento = movimento
        self.margem = margem
        self.janela.encerrar_janela(gesto, movimento, margem, agora)

        if self.estado in ("sucesso", "negado"):
            return

        if gesto == CLASSE_NEUTRA or not movimento:
            self.aguardando_rearme = False
            if movimento:
                self.mensagem = "Não reconheci esse movimento. Tente na próxima janela!"
                self.cor_mensagem = CORES["amarelo_escuro"]
            return

        if self.rearme_nenhum and self.aguardando_rearme:
            self.mensagem = "Aguardando o sistema liberar o próximo gesto..."
            self.cor_mensagem = CORES["texto"]
            return

        if agora - self.t_ultimo_gesto < INTERVALO_MIN_GESTOS_S:
            return

        if margem < self.margem_min:
            self.mensagem = f"Gesto incerto (margem {margem}). Repita!"
            self.cor_mensagem = CORES["amarelo_escuro"]
            self._tocar("erro")
            return

        self.t_ultimo_gesto = agora
        self.aguardando_rearme = self.rearme_nenhum
        self._registrar_gesto(gesto)

    def _registrar_gesto(self, gesto):
        posicao = len(self.sequencia)
        if posicao >= len(SENHA):
            return
        self.sequencia.append(gesto)
        self._tocar("bip")
        n = len(self.sequencia)

        if n < len(SENHA):
            if COMANDO_LED_PROGRESSO is not None:
                self._definir_led("amarelo")
            if self.dica:
                certo = gesto == SENHA[posicao]
                self.mensagem = (
                    f"✓ Certo! Gesto {n} de {len(SENHA)}: {gesto}."
                    if certo
                    else f"✗ Errado: esperado {SENHA[posicao]}, lido {gesto}."
                )
                self.cor_mensagem = CORES["verde_escuro"] if certo else CORES["erro"]
            else:
                self.mensagem = f"Gesto {n} de {len(SENHA)} lido: {gesto}. Faça o próximo!"
                self.cor_mensagem = CORES["texto"]
        else:
            self._julgar()

    def _julgar(self):
        if tuple(self.sequencia) == SENHA:
            self._desbloquear()
            return
        self.estado = "negado"
        self.mensagem = "Senha incorreta. Tente novamente!"
        self.cor_mensagem = CORES["erro"]
        self._tocar("erro")
        self._definir_led("vermelho")
        self._id_reinicio = self.root.after(int(TEMPO_NEGADO_S * 1000), self.reiniciar)

    def _desbloquear(self):
        self.estado = "sucesso"
        self.mensagem = "MOEDA EXTRA! Acesso liberado — LED RGB verde!"
        self.cor_mensagem = CORES["verde_escuro"]
        self._tocar_vinheta()
        self._definir_led("verde")
        self._id_reinicio = self.root.after(int(TEMPO_SUCESSO_S * 1000), self.reiniciar)

    def reiniciar(self):
        if self._id_reinicio is not None:
            try:
                self.root.after_cancel(self._id_reinicio)
            except Exception:
                pass
            self._id_reinicio = None

        self.sequencia.clear()
        self.aguardando_rearme = False
        self.estado = "aguardando"
        self.mensagem = "Tentativa reiniciada. Faça o primeiro gesto!"
        self.cor_mensagem = CORES["texto"]
        self._definir_led("azul")
        self._desenhar()

    # -----------------------------------------------------------------------
    # MODO DEMONSTRACAO (JANELAS CONTINUAS DE 3 SEGUNDOS)
    # -----------------------------------------------------------------------

    def simular_gesto(self, gesto):
        """Agenda um gesto simulado na janela atual (ou na proxima se ja estiver no fim)."""
        t_rel = self._demo_t - self._demo_inicio_janela
        if self._demo_gesto_atual is None and t_rel < JANELA_MS * 0.55:
            self._demo_gesto_atual = gesto
        else:
            self._demo_proximo_gesto = gesto

    def _amostra_demo(self, gesto, t_rel):
        ruido = lambda: random.uniform(-0.35, 0.35)
        if gesto is None or gesto == "N":
            return -1.0, -1.0

        if gesto == "I":
            if 550 <= t_rel <= 2150:
                u = (t_rel - 550) / 1600.0
                return 10.0 + 1.5 * math.sin(math.pi * u) + ruido(), 4.5 + 13.0 * u + ruido()
            return -1.0, -1.0
        if gesto == "L":
            if 450 <= t_rel <= 2350:
                u = (t_rel - 450) / 1900.0
                if u < 0.5:
                    return 6.0 + ruido(), 4.0 + 24.0 * u + ruido()
                return 6.0 + 22.0 * (u - 0.5) + ruido(), 16.0 + ruido()
            return -1.0, -1.0
        if gesto == "O":
            if 400 <= t_rel <= 2500:
                u = (t_rel - 400) / 2100.0
                ang = 2 * math.pi * u
                return 11.0 + 6.0 * math.cos(ang) + ruido(), 11.0 + 6.0 * math.sin(ang) + ruido()
            return -1.0, -1.0
        if 600 <= t_rel <= 2000:
            u = (t_rel - 600) / 1400.0
            return 10.0 + 5.0 * math.sin(6 * math.pi * u) + ruido(), 12.0 + 4.0 * math.cos(5 * math.pi * u) + ruido()
        return -1.0, -1.0

    def _tick_demo(self):
        if self.fechado:
            return

        t_rel = self._demo_t - self._demo_inicio_janela
        d1, d2 = self._amostra_demo(self._demo_gesto_atual, t_rel)
        self._adicionar_evento(("leitura", float(self._demo_t), d1, d2))

        if t_rel >= JANELA_MS:
            g = self._demo_gesto_atual
            if g in ("O", "L", "I"):
                self._adicionar_evento(("gesto", g, True, random.randint(3500, 14500)))
            elif g == "X":
                self._adicionar_evento(("gesto", CLASSE_NEUTRA, True, 0))
            else:
                self._adicionar_evento(("gesto", CLASSE_NEUTRA, False, 0))

            self._demo_inicio_janela = self._demo_t + PERIODO_MS
            self._demo_gesto_atual = self._demo_proximo_gesto
            self._demo_proximo_gesto = None

        self._demo_t += PERIODO_MS
        self.root.after(PERIODO_MS, self._tick_demo)

    def fechar(self):
        if self.fechado:
            return
        self.fechado = True
        self._definir_led("off")
        self.parar.set()
        try:
            if self.audio_disponivel:
                pygame.mixer.stop()
                pygame.mixer.music.stop()
        except Exception:
            pass
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Interface Mario-core para fechadura gestual com LED RGB"
    )
    parser.add_argument("--porta", default=PORTA_PADRAO)
    parser.add_argument("--baud", type=int, default=BAUD_PADRAO)
    parser.add_argument(
        "--demo", action="store_true",
        help="abre a interface sem ESP32 (teclas O, L, I simulam gestos; X = movimento "
             "nao reconhecido; N = sem gesto)"
    )
    parser.add_argument(
        "--margem-min", type=int, default=MARGEM_MIN_PADRAO,
        help="rejeita gestos com margem menor que isso (0 = aceita todos)"
    )
    parser.add_argument(
        "--dica", action="store_true",
        help="modo treino: diz na hora se cada gesto esta certo ou errado"
    )
    parser.add_argument(
        "--ocultar-senha", action="store_true",
        help="oculta as letras da senha fixa na interface"
    )
    parser.add_argument(
        "--rearme-nenhum", action="store_true",
        help="exige uma leitura 'nenhum' entre dois gestos"
    )
    parser.add_argument(
        "--musica", default=None,
        help="arquivo de musica (ogg/wav/mp3) no lugar da trilha sintetizada"
    )
    parser.add_argument("--sem-musica", action="store_true", help="comeca com o som desligado")
    args = parser.parse_args()

    if not args.demo and serial is None:
        raise SystemExit(
            "pyserial não está instalado. Execute: pip install pyserial"
        )

    root = tk.Tk()
    app = FechaduraMario(
        root, args.porta, args.baud, args.demo,
        margem_min=args.margem_min, dica=args.dica, ocultar_senha=args.ocultar_senha,
        rearme_nenhum=args.rearme_nenhum, musica=args.musica, sem_musica=args.sem_musica,
    )
    root.bind("m", lambda _e: app.alternar_som())

    if args.demo:
        root.bind("o", lambda _e: app.simular_gesto("O"))
        root.bind("l", lambda _e: app.simular_gesto("L"))
        root.bind("i", lambda _e: app.simular_gesto("I"))
        root.bind("x", lambda _e: app.simular_gesto("X"))
        root.bind("n", lambda _e: app.simular_gesto("N"))
        app.mensagem = "DEMO: pressione O, L, I no teclado (M liga/desliga o som)."
        app._desenhar()

    root.mainloop()


if __name__ == "__main__":
    main()