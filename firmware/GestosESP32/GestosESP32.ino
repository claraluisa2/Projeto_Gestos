
#include <Arduino.h>
#include <math.h>
#include "extrator_features.h"
#include "gestos_nn.h"

// ============================================================
// SENSORES HC-SR04
// ============================================================

// Pinos utilizados pelo primeiro sensor ultrassônico.
// TRIG envia o pulso de disparo e ECHO recebe o retorno.
#define TRIG1 5
#define ECHO1 18

// Pinos utilizados pelo segundo sensor ultrassônico.
#define TRIG2 6
#define ECHO2 7

// Limites considerados válidos para as distâncias medidas.
// Leituras fora desse intervalo serão descartadas.
#define DIST_MIN_CM 2.0f
#define DIST_MAX_CM 20.0f

// Tempo máximo de espera pelo retorno do pulso ultrassônico.
// Evita que pulseIn fique aguardando indefinidamente.
#define TIMEOUT_US 4000UL

// Intervalo desejado entre ciclos completos de aquisição.
#define PERIODO_MS 70

// Intervalo entre a leitura do primeiro e do segundo sensor.
// Ajuda a evitar interferência entre os sensores ultrassônicos.
#define INTERVALO_SENSORES_MS 30

// ============================================================
// JANELA DE AQUISICAO
// ============================================================

// Cada janela de aquisição possui aproximadamente 3 segundos.
// Ao final dela, os dados são enviados para o processamento.
#define JANELA_MS 3000

// Buffer que armazena as leituras dos dois sensores.
// A capacidade é definida pela quantidade máxima de amostras
// aceita pelo extrator de características.
LeituraSensor buffer[EF_MAX_AMOSTRAS];

// Quantidade de leituras armazenadas na janela atual.
int nLeituras = 0;

// Marca o instante em que a janela atual começou.
uint32_t inicioJanela = 0;

// Indica se existe uma janela de aquisição em andamento.
bool janelaIniciada = false;

// ============================================================
// LEITURA DOS SENSORES
// ============================================================

// Realiza uma medição de distância utilizando um sensor HC-SR04.
//
// Parâmetros:
//   trigPin - pino responsável pelo disparo do sensor.
//   echoPin - pino que recebe o pulso de retorno.
//
// Retorno:
//   Distância em centímetros, caso a leitura seja válida.
//   -1 quando ocorre timeout ou a distância está fora dos limites.
float lerDistancia(int trigPin, int echoPin) {

    // Garante que o pino TRIG esteja inicialmente em nível baixo.
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);

    // Envia um pulso de 10 microssegundos para iniciar a medição.
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);

    // Finaliza o pulso de disparo.
    digitalWrite(trigPin, LOW);

    // Mede quanto tempo o sinal ECHO permanece em nível alto.
    // O resultado representa o tempo de ida e volta do ultrassom.
    unsigned long duracao =
        pulseIn(echoPin, HIGH, TIMEOUT_US);

    // Se nenhuma resposta for recebida dentro do timeout,
    // considera a leitura inválida.
    if (duracao == 0) {
        return -1;
    }

    // Converte o tempo do pulso em distância.
    // O fator 58 é uma aproximação utilizada pelo HC-SR04
    // para converter microssegundos em centímetros.
    float distancia = duracao / 58.0f;

    // Descarta distâncias fora da faixa de operação definida
    // para este projeto.
    if (distancia < DIST_MIN_CM ||
        distancia > DIST_MAX_CM) {
        return -1;
    }

    // Retorna a distância medida em centímetros.
    return distancia;
}

// ============================================================
// ENVIO DOS DADOS PARA O MONITOR PYTHON
// ============================================================

// Envia uma leitura individual dos sensores pela comunicação serial.
//
// Formato transmitido:
// D,tempo_ms,d1,d2
//
// Exemplo:
// D,150,12.35,15.20
//
// O prefixo D identifica uma mensagem contendo dados dos sensores.
void enviarDados(float tempo, float d1, float d2) {

    // Identificador da mensagem: dados.
    Serial.print("D,");

    // Envia o instante relativo da leitura, sem casas decimais.
    Serial.print(tempo, 0);

    Serial.print(",");

    // Envia a distância do primeiro sensor com duas casas decimais.
    Serial.print(d1, 2);

    Serial.print(",");

    // Envia a distância do segundo sensor e finaliza a linha.
    Serial.println(d2, 2);
}

// Envia o resultado da classificação para o monitor Python.
//
// Formato transmitido:
// G,gesto,movimento,margem
//
// O prefixo G identifica uma mensagem contendo o resultado
// da classificação realizada pela rede neural.
void enviarResultado(
    const char* gesto,
    bool movimento,
    int32_t margem
) {

    // Identificador da mensagem: resultado do gesto.
    Serial.print("G,");

    // Nome da classe prevista pela rede neural.
    Serial.print(gesto);

    Serial.print(",");

    // Converte o booleano em um valor numérico:
// 1 representa movimento detectado; 0 representa ausência de movimento.
    Serial.print(movimento ? 1 : 0);

    Serial.print(",");

    // Envia a margem entre os dois maiores logits.
    Serial.println(margem);
}

// ============================================================
// PROCESSAMENTO DA JANELA
// ============================================================

// Executa todo o pipeline de processamento sobre a janela atual.
//
// Etapas:
// 1. Extrai as 38 características dos dados dos sensores;
// 2. Quantiza as características para int8;
// 3. Executa a inferência da rede neural;
// 4. Envia o resultado ao monitor Python.
void processarJanela() {

    // Vetor que receberá as 38 características extraídas.
    float features[EF_N_FEATURES];

    // Vetor de entrada da rede neural após a quantização.
    int8_t entrada[GNN_N_ENTRADA];

    // Armazena a margem entre as duas maiores pontuações da rede.
    int32_t margem = 0;

    // Indica se o extrator identificou movimento na janela.
    bool movimento = false;

    // Executa a limpeza dos dados, a detecção de movimento,
    // a reamostragem e a extração das características.
    //
    // O endereço de movimento permite que a função informe
    // se encontrou movimento durante o processamento.
    bool sucesso = extrairFeatures(
        buffer,
        nLeituras,
        features,
        &movimento
    );

    // Se não foi possível extrair as features
    // Sem características válidas, não é possível classificar
    // a sequência com a rede neural.
    if (!sucesso) {

        // Envia o resultado padrão correspondente à ausência
        // de uma classificação válida.
        enviarResultado("nenhum", false, 0);

        return;
    }

    // ========================================================
    // QUANTIZACAO DAS CARACTERISTICAS
    // ========================================================

    // Converte as características de ponto flutuante para int8.
    //
    // A escala GNN_ENTRADA_ESCALA deve ser a mesma utilizada
    // durante a quantização das entradas no treinamento.
    for (int i = 0; i < GNN_N_ENTRADA; i++) {

        // Multiplica a característica pela escala de entrada.
        float valor =
            features[i] * GNN_ENTRADA_ESCALA;

        // Arredonda o valor para o inteiro mais próximo.
        // floorf(valor + 0.5f) realiza o arredondamento
        // utilizado nesta implementação.
        int32_t quantizado =
            (int32_t)floorf(valor + 0.5f);

        // Limita o resultado ao maior valor representável
        // por um inteiro com sinal de 8 bits.
        if (quantizado > 127) quantizado = 127;

        // Limita o resultado ao menor valor representável
        // por um inteiro com sinal de 8 bits.
        if (quantizado < -128) quantizado = -128;

        // Armazena a característica quantizada no vetor de entrada.
        entrada[i] = (int8_t)quantizado;
    }

    // ========================================================
    // CLASSIFICACAO PELA REDE NEURAL
    // ========================================================

    // Executa a inferência utilizando os pesos e vieses
    // armazenados em model.h.
    //
    // Retorna o índice da classe prevista e preenche margem
    // com a diferença entre os dois maiores logits.
    int classe = gnn_classificar(entrada, &margem);

    // ========================================================
    // ENVIO DO RESULTADO
    // ========================================================

    // Utiliza o índice retornado pela rede para acessar
    // o nome correspondente no vetor de classes.
    //
    // Também envia a informação de movimento e a margem
    // calculada durante a classificação.
    enviarResultado(
        GNN_CLASSES[classe],
        movimento,
        margem
    );
}

// ============================================================
// SETUP
// ============================================================

// Executado uma única vez quando o ESP32 é inicializado.
//
// Configura a comunicação serial e os pinos dos sensores.
void setup() {

    // Inicializa a comunicação serial com velocidade de 115200 baud.
    Serial.begin(115200);

    // Configura os pinos de disparo como saídas.
    pinMode(TRIG1, OUTPUT);
    pinMode(TRIG2, OUTPUT);

    // Configura os pinos de retorno como entradas.
    pinMode(ECHO1, INPUT);
    pinMode(ECHO2, INPUT);

    // Mantém os pinos TRIG em nível baixo antes das medições.
    digitalWrite(TRIG1, LOW);
    digitalWrite(TRIG2, LOW);

    // Aguarda um segundo para estabilização após a inicialização.
    delay(1000);

    // Envia mensagens iniciais para identificar o dispositivo
    // e informar que a comunicação serial foi iniciada.
    Serial.println("ESP32-S3 - MONITOR DE GESTOS");
    Serial.println("Comunicacao serial iniciada.");
}

// ============================================================
// LOOP
// ============================================================

// Executado continuamente após o setup.
//
// Cada ciclo realiza:
// 1. Leitura dos dois sensores;
// 2. Armazenamento das leituras no buffer;
// 3. Envio dos dados para o monitor Python;
// 4. Verificação do encerramento da janela;
// 5. Processamento e classificação quando a janela termina.
//
// O controle de tempo busca manter um período de aquisição
// próximo de PERIODO_MS.
void loop() {

    // Guarda o instante previsto para a próxima execução.
    // A variável static preserva seu valor entre chamadas do loop.
    static uint32_t proxima = millis();

    // Registra o instante atual em milissegundos.
    uint32_t t = millis();

    // ========================================================
    // LEITURA DOS SENSORES
    // ========================================================

    // Leitura do sensor X
    float d1 = lerDistancia(TRIG1, ECHO1);

    // Aguarda antes de acionar o segundo sensor.
    // Essa separação ajuda a reduzir interferências
    // causadas pela sobreposição dos pulsos ultrassônicos.
    delay(INTERVALO_SENSORES_MS);

    // Leitura do sensor Y
    float d2 = lerDistancia(TRIG2, ECHO2);

    // ========================================================
    // CONTROLE DA JANELA DE AQUISICAO
    // ========================================================

    // Inicia uma nova janela
    if (!janelaIniciada) {

        // Registra o instante inicial da nova janela.
        inicioJanela = t;

        // Limpa a quantidade de leituras armazenadas.
        nLeituras = 0;

        // Indica que a aquisição da janela foi iniciada.
        janelaIniciada = true;
    }

    // Calcula o tempo decorrido desde o início da janela.
    // Todas as leituras terão seus tempos registrados
    // em relação a essa referência.
    uint32_t tempoRelativo = t - inicioJanela;

    // ========================================================
    // ARMAZENAMENTO DAS LEITURAS
    // ========================================================

    // Armazena as leituras
    // Verifica se ainda existe espaço no buffer antes de inserir
    // uma nova amostra, evitando ultrapassar seus limites.
    if (nLeituras < EF_MAX_AMOSTRAS) {

        // Armazena o instante relativo da leitura.
        buffer[nLeituras].tempo_ms = tempoRelativo;

        // Armazena a distância medida pelo primeiro sensor.
        buffer[nLeituras].d1 = d1;

        // Armazena a distância medida pelo segundo sensor.
        buffer[nLeituras].d2 = d2;

        // Avança o contador para a próxima posição disponível.
        nLeituras++;
    }

    // ========================================================
    // COMUNICACAO SERIAL COM O PYTHON
    // ========================================================

    // Envia os dados continuamente para o Python.
    // Assim, o monitor pode exibir as leituras em tempo real,
    // mesmo antes do processamento da janela ser concluído.
    enviarDados(tempoRelativo, d1, d2);

    // ========================================================
    // FINALIZACAO E PROCESSAMENTO DA JANELA
    // ========================================================

    // Processa a janela após aproximadamente 3 segundos.
    if (tempoRelativo >= JANELA_MS) {

        // Executa a extração de características e a classificação
        // utilizando todas as leituras armazenadas.
        processarJanela();

        // Prepara o contador para a próxima janela.
        nLeituras = 0;

        // Indica que a próxima janela deverá ser inicializada.
        janelaIniciada = false;
    }

    // ========================================================
    // CONTROLE DO PERIODO DE AQUISICAO
    // ========================================================

    // Avança o instante previsto para a próxima execução.
    // Isso busca manter um período regular entre as leituras,
    // em vez de simplesmente esperar 70 ms após cada ciclo.
    proxima += PERIODO_MS;

    // Calcula quanto tempo ainda falta até a próxima execução.
    // A conversão para int32_t permite identificar valores negativos
    // quando o ciclo já ultrapassou o instante previsto.
    int32_t resta =
        (int32_t)(proxima - millis());

    // Se ainda existe tempo disponível, aguarda o restante.
    if (resta > 0) {
        delay(resta);
    }
    // Se o processamento ultrapassou o período previsto,
    // redefine a referência para evitar acumular atrasos.
    else {
        proxima = millis();
    }
}
