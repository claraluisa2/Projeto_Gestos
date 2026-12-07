
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Monitor de gestos - ESP32-S3 (2x HC-SR04 + rede neural)

Este programa recebe os dados enviados pelo ESP32-S3 através da porta
serial e apresenta as leituras dos sensores e os resultados da
classificação em uma interface gráfica em tempo real.

Formatos de comunicação aceitos:

  D,tempo_ms,d1,d2          -> leituras dos sensores (a cada ~70 ms)
  G,gesto,movimento,margem  -> resultado da classificação (a cada janela de 3 s)

Também aceita o formato do firmware de COLETA (sem prefixo):
  tempo_ms,d1,d2

Nesse segundo formato, o programa recebe somente as leituras dos sensores,
sem resultados de classificação. Por isso, o próprio monitor identifica
o encerramento das janelas de 3 segundos utilizando o relógio do ESP32.

O tempo apresentado nos gráficos é relativo ao início de cada janela:
a primeira leitura recebe o tempo 0. Esse valor é calculado pelo monitor
a partir dos timestamps enviados pelo ESP32.

Instalação:
  pip install pyserial matplotlib

Uso:
  python monitor_gestos.py                     # usa a porta fixa COM4
  python monitor_gestos.py --porta COM5        # usa outra porta, se precisar
  python monitor_gestos.py --listar            # lista as portas seriais
  python monitor_gestos.py --demo              # dados simulados (sem hardware)

Atenção: somente um programa pode acessar a porta serial por vez.
Feche o script de coleta e o monitor serial da IDE antes de executar este.
"""

# Bibliotecas nativas do Python
import argparse       # Leitura de argumentos passados pelo terminal
import random         # Geração de dados aleatórios para o modo demonstração
import sys            # Encerramento do programa com mensagens de erro
import threading      # Execução simultânea da leitura serial e da interface
import time           # Controle de intervalos e pausas na execução
from collections import deque  # Fila com tamanho máximo para o histórico

# Bibliotecas externas utilizadas na interface gráfica
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
from matplotlib.gridspec import GridSpec


# ---- Mesmos valores do firmware -------------------------------------------
# Parâmetros de aquisição e classificação utilizados também no ESP32.
JANELA_MS = 3000       # Duração de cada janela de aquisição (3 segundos)
PERIODO_MS = 70        # Intervalo aproximado entre leituras dos sensores
DIST_MIN_CM = 2.0      # Distância mínima considerada válida
DIST_MAX_CM = 20.0     # Distância máxima considerada válida

# ---- Porta serial ---------------------------------------------------------
PORTA_PADRAO = "COM4"  # Porta utilizada quando nenhuma é informada

# ---- Configurações da interface -------------------------------------------
HISTORICO_MAX = 10                  # Quantidade máxima de resultados no histórico
INTERVALO_ATUALIZACAO_MS = 50       # Intervalo de atualização da interface (50 ms)

# Cores utilizadas para diferenciar os elementos da interface
COR_D1 = "#4cc9f0"      # Azul: primeiro sensor
COR_D2 = "#f72585"      # Rosa: segundo sensor
COR_OK = "#06d6a0"      # Verde: movimento reconhecido
COR_NEUTRA = "#9aa0a6"  # Cinza: estado neutro ou sem reconheciment

CORES_GESTOS = {
    "O": "#FF00AE",  # Azul
    "L": "#07f8d8",  # Verde
    "I": "#efe809",  # Vermelho
}

# Representa uma leitura inválida nos gráficos.
# O Matplotlib ignora valores NaN, evitando desenhar pontos para leituras inválidas.
NAN = float("nan")


# =============================================================================
# ESTADO COMPARTILHADO ENTRE A THREAD DE LEITURA E A INTERFACE
# =============================================================================

class Estado:
    """
    Armazena os dados recebidos do ESP32 e as informações utilizadas
    pela interface gráfica.

    Essa classe funciona como um ponto de compartilhamento de informações
    entre a thread responsável pela comunicação serial e a interface.

    O Lock impede que duas threads acessem ou modifiquem os dados
    compartilhados simultaneamente, evitando inconsistências.
    """

    def __init__(self):
        # Protege os dados compartilhados contra acessos simultâneos.
        self.lock = threading.Lock()

        # Dados da janela de aquisição que está sendo preenchida.
        # Os tempos são armazenados relativamente ao início da janela.
        self.t, self.d1, self.d2 = [], [], []

        self.t0 = None            # Timestamp da primeira leitura da janela
        self.t_esp_ultimo = None  # Último timestamp recebido (detecta reinício)

        # Dados da última janela concluída.
        # São mantidos separados para que o gráfico anterior permaneça visível
        # enquanto uma nova janela está sendo preenchida.
        self.ult_t, self.ult_d1, self.ult_d2 = [], [], []

        # Informações do último resultado produzido pela rede neural.
        self.gesto = None
        self.movimento = None
        self.margem = None

        self.total_janelas = 0
        self.historico = deque(maxlen=HISTORICO_MAX)

        # Informações utilizadas para diagnosticar a comunicação serial.
        self.linhas_ok = 0
        self.linhas_ignoradas = 0
        self.ultima_ignorada = ""

        # Indica se o firmware está enviando dados no formato de coleta,
        # ou seja, sem os prefixos "D," e "G,".
        self.modo_coleta = False

        self.status = "Iniciando..."

    def _limpar_janela_atual(self):
        """
        Limpa os dados da janela em andamento.

        O timestamp inicial também é reiniciado para que a próxima
        leitura recebida seja considerada o tempo zero da nova janela.
        """
        self.t, self.d1, self.d2 = [], [], []
        self.t0 = None

    def novo_dado(self, t, d1, d2, formato_coleta=False):
        """
        Recebe uma nova leitura dos sensores e adiciona os valores
        às listas correspondentes.

        Parâmetros:
            t: timestamp enviado pelo ESP32, em milissegundos.
            d1: distância medida pelo primeiro sensor.
            d2: distância medida pelo segundo sensor.
            formato_coleta: indica se os dados vieram do firmware
                            de coleta, sem prefixo.
        """

        # O firmware devolve -1 quando a leitura é inválida ou está fora
        # da faixa de medição. O NaN permite representar essa ausência
        # de leitura sem gerar pontos artificiais nos gráficos.
        d1 = NAN if d1 < 0 else d1
        d2 = NAN if d2 < 0 else d2

        # O Lock garante que a interface não acesse as listas enquanto
        # elas estão sendo modificadas por esta função.
        with self.lock:

            if formato_coleta:
                self.modo_coleta = True

            # Se o timestamp recebido for menor que o anterior,
            # significa que o ESP32 provavelmente reiniciou.
            # Nesse caso, descartamos os dados da janela incompleta.
            if self.t_esp_ultimo is not None and t < self.t_esp_ultimo:
                self._limpar_janela_atual()

            self.t_esp_ultimo = t

            # No firmware de coleta não existe uma mensagem "G" indicando
            # o fim da janela. Portanto, o próprio monitor verifica se
            # já transcorreram os 3000 ms previstos.
            if (formato_coleta and self.t0 is not None
                    and t - self.t0 >= JANELA_MS):

                # Preserva os dados da janela concluída para exibição.
                self.ult_t, self.ult_d1, self.ult_d2 = self.t, self.d1, self.d2

                # Prepara as estruturas para receber uma nova janela.
                self._limpar_janela_atual()

            # A primeira leitura recebida define o início da janela.
            if self.t0 is None:
                self.t0 = t

            # Armazena o tempo relativo ao início da janela,
            # junto com as distâncias medidas pelos dois sensores.
            self.t.append(t - self.t0)
            self.d1.append(d1)
            self.d2.append(d2)

    def novo_resultado(self, gesto, movimento, margem):
        """
        Recebe o resultado da classificação enviado pelo firmware.

        Além de atualizar as informações do último resultado,
        encerra a janela atual, preserva suas leituras e registra
        o resultado no histórico.
        """
        with self.lock:

            # A mensagem de classificação indica que a janela terminou.
            # Os dados são preservados para permanecerem no gráfico inferior.
            self.ult_t, self.ult_d1, self.ult_d2 = self.t, self.d1, self.d2

            # Limpa a janela para iniciar uma nova aquisição.
            self._limpar_janela_atual()

            # Atualiza os dados da última classificação.
            self.gesto = gesto
            self.movimento = movimento
            self.margem = margem

            # Incrementa o contador e adiciona o resultado mais recente
            # no início do histórico.
            self.total_janelas += 1
            self.historico.appendleft(
                (self.total_janelas, gesto, movimento, margem)
            )

    def contar_linha(self, reconhecida, linha=""):
        """
        Atualiza os contadores de diagnóstico da comunicação serial.

        Linhas reconhecidas são contabilizadas como válidas.
        Linhas em formato inesperado ou com valores inválidos
        são registradas como ignoradas.
        """
        with self.lock:
            if reconhecida:
                self.linhas_ok += 1
            else:
                self.linhas_ignoradas += 1
                self.ultima_ignorada = linha

    def snapshot(self):
        """
        Retorna uma cópia do estado atual do programa.

        A interface utiliza esse método para obter os dados sem acessar
        diretamente as estruturas compartilhadas.

        As listas são copiadas para evitar que a interface trabalhe
        sobre referências que podem ser modificadas pela thread serial.
        """
        with self.lock:
            return {
                "t": list(self.t),
                "d1": list(self.d1),
                "d2": list(self.d2),
                "ult_t": list(self.ult_t),
                "ult_d1": list(self.ult_d1),
                "ult_d2": list(self.ult_d2),
                "gesto": self.gesto,
                "movimento": self.movimento,
                "margem": self.margem,
                "total": self.total_janelas,
                "historico": list(self.historico),
                "status": self.status,
                "ok": self.linhas_ok,
                "ignoradas": self.linhas_ignoradas,
                "ultima_ignorada": self.ultima_ignorada,
                "modo_coleta": self.modo_coleta,
            }


# =============================================================================
# LEITURA SERIAL
# =============================================================================

def processar_linha(linha, estado):
    """
    Interpreta as mensagens recebidas pela porta serial.

    Existem três formatos aceitos:

      D,tempo_ms,d1,d2          -> leituras do firmware de inferência
      G,gesto,movimento,margem  -> classificação do firmware de inferência
      tempo_ms,d1,d2            -> leituras do firmware de coleta

    Qualquer mensagem que não corresponda a esses formatos é contabilizada
    como ignorada e pode ser consultada no diagnóstico da interface.
    """

    # Separa os campos da mensagem utilizando a vírgula como delimitador.
    partes = linha.strip().split(",")

    try:

        # Mensagem de dados: converte timestamp e distâncias para números
        # e encaminha as leituras para o estado compartilhado.
        if partes[0] == "D" and len(partes) == 4:
            estado.novo_dado(
                float(partes[1]), float(partes[2]), float(partes[3])
            )

        # Mensagem de classificação:
        # o campo movimento é convertido para booleano (1 = True).
        # A margem é convertida para inteiro.
        elif partes[0] == "G" and len(partes) == 4:
            estado.novo_resultado(
                partes[1], partes[2] == "1", int(partes[3])
            )

        # Mensagem do firmware de coleta, que não utiliza prefixos.
        # Nesse caso, o quarto argumento identifica o formato recebido.
        elif len(partes) == 3:
            estado.novo_dado(
                float(partes[0]), float(partes[1]), float(partes[2]),
                formato_coleta=True,
            )

        else:
            # A estrutura da mensagem não corresponde a nenhum formato aceito.
            estado.contar_linha(False, linha)
            return

    except ValueError:
        # Ocorre quando algum campo não pode ser convertido para o tipo
        # esperado. Pode acontecer durante a inicialização da serial,
        # quando o ESP32 ainda está enviando mensagens de boot.
        estado.contar_linha(False, linha)
        return

    # Se a execução chegou até aqui, a mensagem foi interpretada corretamente.
    estado.contar_linha(True)


def thread_serial(porta, baud, estado, parar):
    """
    Executa a comunicação serial em uma thread independente.

    Dessa forma, a leitura dos dados do ESP32 não bloqueia a interface gráfica.

    A função também tenta restabelecer a conexão automaticamente caso
    ocorra uma falha na comunicação.
    """
    import serial

    # Mantém a tentativa de conexão enquanto o programa não solicitar
    # o encerramento da thread.
    while not parar.is_set():
        try:

            # Abre a porta serial com timeout de 1 segundo.
            # O bloco with garante o fechamento da conexão ao sair dele.
            with serial.Serial(porta, baud, timeout=1) as ser:
                estado.status = f"Conectado em {porta} @ {baud} baud"

                while not parar.is_set():

                    # Lê uma linha completa enviada pelo ESP32.
                    bruto = ser.readline()

                    if not bruto:
                        continue

                    # Decodifica os bytes recebidos para texto.
                    # errors="ignore" descarta caracteres que não possam
                    # ser interpretados como UTF-8.
                    linha = bruto.decode("utf-8", errors="ignore").strip()

                    if not linha:
                        continue

                    # Encaminha a mensagem para identificação e processamento.
                    processar_linha(linha, estado)

        except (serial.SerialException, OSError) as erro:

            # Se a conexão falhar, atualiza o status e aguarda um segundo
            # antes de tentar abrir a porta novamente.
            estado.status = f"Sem conexão ({erro}). Tentando novamente..."
            time.sleep(1)


def thread_demo(estado, parar):
    """
    Gera dados simulados para testar a interface sem utilizar o ESP32.

    Simula uma mão passando de um sensor para o outro, produzindo
    leituras que representam a aproximação e o afastamento de um objeto.
    """
    estado.status = "MODO DEMONSTRAÇÃO (dados simulados)"

    while not parar.is_set():

        # Define aleatoriamente o sentido do movimento:
        # 1 representa X -> Y e -1 representa Y -> X.
        sentido = random.choice([1, -1])

        # Os centros representam os instantes em que a mão passa
        # mais próxima de cada sensor.
        centros = (900, 1700) if sentido == 1 else (1700, 900)
        t = 0

        while not parar.is_set():
            d = []

            # Gera uma leitura para cada sensor.
            for centro in centros:

                # Quando o instante está próximo do centro do movimento,
                # simula uma distância válida entre 8 e 12 cm,
                # adicionando uma pequena variação aleatória.
                if abs(t - centro) < 350:
                    d.append(
                        8 + 4 * abs(t - centro) / 350
                        + random.uniform(-0.3, 0.3)
                    )

                else:
                    # Fora do período de aproximação, simula ausência de objeto.
                    d.append(-1)

            # Envia os dados simulados para a mesma estrutura utilizada
            # pela comunicação serial.
            estado.novo_dado(t, d[0], d[1])
            estado.contar_linha(True)

            # Finaliza a simulação quando a janela de 3 segundos termina.
            if t >= JANELA_MS:
                break

            # Aguarda o intervalo entre leituras e avança o tempo simulado.
            time.sleep(PERIODO_MS / 1000)
            t += PERIODO_MS

        # Ao final da janela, gera um resultado fictício de classificação.
        nome = "demo_X->Y" if sentido == 1 else "demo_Y->X"
        estado.novo_resultado(nome, True, random.randint(20, 120))


# =============================================================================
# INTERFACE GRÁFICA
# =============================================================================

def configurar_eixo(ax, titulo):
    """
    Configura os parâmetros visuais de um gráfico.

    Define título, limites dos eixos, identificação das unidades,
    regiões de referência e grade.
    """

    ax.set_title(titulo, loc="left", fontsize=11)

    # O eixo horizontal representa o tempo dentro da janela de 3 segundos.
    ax.set_xlim(0, JANELA_MS)

    # O eixo vertical representa a distância medida pelos sensores.
    ax.set_ylim(0, DIST_MAX_CM + 2)

    ax.set_xlabel("tempo dentro da janela (ms)")
    ax.set_ylabel("distância (cm)")

    # Destaca visualmente a região abaixo da distância mínima válida.
    ax.axhspan(0, DIST_MIN_CM, color="white", alpha=0.08)

    # Linha tracejada indicando o limite máximo de medição.
    ax.axhline(DIST_MAX_CM, color="white", alpha=0.25, linestyle="--",
               linewidth=1)

    ax.grid(alpha=0.2)


def criar_interface(estado):
    """
    Cria a interface gráfica do monitor.

    A tela é dividida em três áreas principais:
      1. Gráfico das leituras da janela atual.
      2. Gráfico da última janela concluída.
      3. Painel com o resultado da classificação e o histórico.

    Retorna a figura e a função responsável por atualizar seus elementos.
    """

    # Aplica o tema escuro à interface.
    plt.style.use("dark_background")

    fig = plt.figure(figsize=(12.5, 7))
    fig.canvas.manager.set_window_title("Monitor de Gestos - ESP32-S3")

    # GridSpec permite organizar os gráficos em uma grade com proporções
    # diferentes entre a área dos gráficos e o painel de informações.
    gs = GridSpec(2, 2, figure=fig, width_ratios=[3, 1.25],
                  hspace=0.45, wspace=0.12,
                  left=0.06, right=0.98, top=0.93, bottom=0.09)

    # Define os três espaços da interface.
    ax_live = fig.add_subplot(gs[0, 0])  # Gráfico da janela atual
    ax_last = fig.add_subplot(gs[1, 0])  # Gráfico da última janela concluída
    ax_info = fig.add_subplot(gs[:, 1])  # Painel lateral de informações

    # O painel lateral não utiliza eixos cartesianos.
    ax_info.axis("off")

    configurar_eixo(ax_live, "Janela atual")
    configurar_eixo(ax_last, "Última janela concluída")

    # Define as características visuais das linhas dos gráficos.
    kw = dict(marker="o", markersize=3, linewidth=1.5)

    # Linhas correspondentes aos sensores X e Y.
    live_d1, = ax_live.plot([], [], color=COR_D1, label="Sensor X (d1)", **kw)
    live_d2, = ax_live.plot([], [], color=COR_D2, label="Sensor Y (d2)", **kw)

    last_d1, = ax_last.plot([], [], color=COR_D1, label="Sensor X (d1)", **kw)
    last_d2, = ax_last.plot([], [], color=COR_D2, label="Sensor Y (d2)", **kw)

    ax_live.legend(loc="upper right", fontsize=9)

    # -------------------------------------------------------------------------
    # Painel de informações
    # -------------------------------------------------------------------------

    # Título da área de classificação.
    ax_info.text(0.5, 0.97, "RESULTADO", ha="center", va="top",
                 fontsize=11, color=COR_NEUTRA, transform=ax_info.transAxes)

    # Elemento que exibe o nome do gesto reconhecido.
    txt_gesto = ax_info.text(0.5, 0.86, "aguardando...", ha="center",
                             va="center", fontsize=24, fontweight="bold",
                             color=COR_NEUTRA, transform=ax_info.transAxes)

    # Elementos que exibem se houve movimento e a margem da classificação.
    txt_mov = ax_info.text(0.5, 0.74, "", ha="center", va="center",
                           fontsize=13, transform=ax_info.transAxes)

    txt_margem = ax_info.text(0.5, 0.68, "", ha="center", va="center",
                              fontsize=13, transform=ax_info.transAxes)

    # Área destinada ao histórico das últimas classificações.
    ax_info.text(0.04, 0.58, "HISTÓRICO", ha="left", va="top",
                 fontsize=10, color=COR_NEUTRA, transform=ax_info.transAxes)

    txt_hist = ax_info.text(0.04, 0.54, "", ha="left", va="top",
                            fontsize=10, family="monospace",
                            transform=ax_info.transAxes)

    # Texto localizado no rodapé da janela, utilizado para informar
    # o estado da conexão e eventuais problemas na comunicação.
    txt_status = fig.text(0.01, 0.012, "", fontsize=9, color=COR_NEUTRA)

    def atualizar(_frame):
        """
        Atualiza os elementos visuais da interface.

        É chamada periodicamente pelo FuncAnimation.
        Obtém uma cópia do estado atual e utiliza essas informações
        para atualizar os gráficos, o resultado e o diagnóstico serial.
        """

        # Obtém os dados mais recentes sem acessar diretamente
        # as estruturas compartilhadas entre as threads.
        s = estado.snapshot()

        # ---------------------------------------------------------------------
        # Atualização dos gráficos
        # ---------------------------------------------------------------------

        # Atualiza as curvas do gráfico em tempo real.
        live_d1.set_data(s["t"], s["d1"])
        live_d2.set_data(s["t"], s["d2"])

        # Atualiza as curvas referentes à última janela concluída.
        last_d1.set_data(s["ult_t"], s["ult_d1"])
        last_d2.set_data(s["ult_t"], s["ult_d2"])

        # Obtém o último tempo registrado para mostrar o progresso
        # da janela atual em relação aos 3 segundos previstos.
        t_atual = s["t"][-1] if s["t"] else 0

        ax_live.set_title(
            f"Janela atual  -  {t_atual / 1000:.1f} / {JANELA_MS / 1000:.1f} s",
            loc="left", fontsize=11,
        )

        # ---------------------------------------------------------------------
        # Atualização do resultado da classificação
        # ---------------------------------------------------------------------

        # Antes da primeira classificação, exibe uma mensagem de espera.
        if s["gesto"] is None:

            # No firmware de coleta não existe classificação.
            # Por isso, a interface informa que somente os sensores estão ativos.
            txt_gesto.set_text(
                "só sensores" if s["modo_coleta"] else "aguardando..."
            )

            txt_gesto.set_color(COR_NEUTRA)
            txt_mov.set_text("")
            txt_margem.set_text("")

            ax_last.set_title("Última janela concluída", loc="left",
                              fontsize=11)

        else:

            # Considera o movimento reconhecido quando o firmware informa
            # movimento verdadeiro e o gesto não é "nenhum".
            reconhecido = s["movimento"] and s["gesto"] != "nenhum"

            # Utiliza verde para reconhecimento e cinza para os demais casos.
            cor = CORES_GESTOS.get(s["gesto"], COR_OK) if reconhecido else COR_NEUTRA

            txt_gesto.set_text(s["gesto"])
            txt_gesto.set_color(cor)

            # Apresenta o resultado booleano de detecção de movimento.
            txt_mov.set_text(
                "Movimento: " + ("SIM" if s["movimento"] else "NÃO")
            )

            txt_mov.set_color(COR_OK if s["movimento"] else COR_NEUTRA)

            # Exibe a margem enviada pelo firmware.
            txt_margem.set_text(f"Margem: {s['margem']}")

            # Identifica a última janela concluída pelo número e pelo gesto.
            ax_last.set_title(
                f"Última janela concluída  -  #{s['total']}: {s['gesto']}",
                loc="left", fontsize=11, color=cor,
            )

        # ---------------------------------------------------------------------
        # Atualização do histórico
        # ---------------------------------------------------------------------

        # Formata cada resultado para facilitar sua leitura no painel lateral.
        linhas = [
            f"{n:03d}  {g[:14]:<14} {'mov' if m else '---'}  {mg:>5}"
            for n, g, m, mg in s["historico"]
        ]

        # Junta os resultados em um texto com uma classificação por linha.
        txt_hist.set_text("\n".join(linhas))

        # ---------------------------------------------------------------------
        # Rodapé: conexão e diagnóstico da comunicação serial
        # ---------------------------------------------------------------------

        status = s["status"]

        if s["ok"] > 0:

            # Informa a quantidade de mensagens processadas corretamente.
            status += f"  |  {s['ok']} linhas ok"

            if s["modo_coleta"]:
                status += " (firmware de coleta: sem classificação)"

        elif s["ignoradas"] > 0:

            # Caso nenhuma mensagem tenha sido reconhecida, informa
            # quantas foram recebidas e apresenta uma amostra da última.
            status += (
                f"  |  ATENÇÃO: {s['ignoradas']} linhas recebidas, "
                f"nenhuma reconhecida. Última: {s['ultima_ignorada'][:40]!r}"
            )

        else:
            status += "  |  nenhuma linha recebida ainda"

        txt_status.set_text(status)

    # Retorna a figura e a função de atualização para serem utilizadas
    # pelo mecanismo de animação do Matplotlib.
    return fig, atualizar


# =============================================================================
# MAIN
# =============================================================================

def main():
    """
    Função principal do programa.

    Responsável por:
      - Interpretar os argumentos informados pelo usuário.
      - Inicializar o estado compartilhado.
      - Selecionar o modo de execução (serial ou demonstração).
      - Iniciar a thread de aquisição.
      - Criar e executar a interface gráfica.
    """

    # Configuração dos argumentos aceitos pelo terminal.
    ap = argparse.ArgumentParser(description="Monitor de gestos ESP32-S3")

    ap.add_argument("--porta", default=PORTA_PADRAO,
                    help=f"porta serial (padrão: {PORTA_PADRAO})")

    ap.add_argument("--baud", type=int, default=115200)

    ap.add_argument("--listar", action="store_true",
                    help="lista as portas seriais e sai")

    ap.add_argument("--demo", action="store_true",
                    help="usa dados simulados (não precisa do ESP32)")

    args = ap.parse_args()

    # Inicializa o objeto que armazenará os dados compartilhados.
    estado = Estado()

    # Evento utilizado para sinalizar às threads que devem encerrar.
    parar = threading.Event()

    # -------------------------------------------------------------------------
    # Seleção do modo de execução
    # -------------------------------------------------------------------------

    if args.demo:

        # No modo demonstração, utiliza uma thread que gera dados fictícios.
        alvo = threading.Thread(target=thread_demo,
                                args=(estado, parar), daemon=True)

    else:

        # Verifica se a biblioteca pyserial está instalada.
        try:
            import serial  # noqa: F401
            from serial.tools import list_ports

        except ImportError:
            sys.exit("pyserial não instalado. Rode: pip install pyserial")

        # Se o usuário solicitou a listagem de portas, exibe os dispositivos
        # disponíveis e encerra sem abrir a interface gráfica.
        if args.listar:
            for p in list_ports.comports():
                print(f"{p.device:<15} {p.description}")
            return

        porta = args.porta

        estado.status = f"Conectando em {porta}..."

        # A leitura serial acontece em uma thread separada para não bloquear
        # a atualização da interface gráfica.
        alvo = threading.Thread(target=thread_serial,
                                args=(porta, args.baud, estado, parar),
                                daemon=True)

    # Inicia a thread selecionada.
    alvo.start()

    # Cria a interface gráfica e obtém sua função de atualização.
    fig, atualizar = criar_interface(estado)

    # FuncAnimation executa a função atualizar periodicamente,
    # mantendo os gráficos e as informações sincronizados com os dados.
    anim = FuncAnimation(fig, atualizar,  # noqa: F841
                         interval=INTERVALO_ATUALIZACAO_MS,
                         cache_frame_data=False)

    try:
        # Abre a janela gráfica e mantém o programa em execução.
        plt.show()

    finally:
        # Quando a janela é fechada, sinaliza à thread para encerrar.
        parar.set()


# Ponto de entrada do programa:
# main() só é executada quando este arquivo é executado diretamente,
# e não quando é importado como módulo por outro arquivo.
if __name__ == "__main__":
    main()
