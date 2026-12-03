
#pragma once

#include <Arduino.h>
#include <math.h>

// ============================================================
// CONFIGURACOES IGUAIS AO PYTHON
// ============================================================

// Quantidade de pontos usados para representar a trajetória.
// Cada ponto possui duas coordenadas: X e Y.
#define EF_N_PONTOS       16

// Quantidade total de características extraídas:
// 32 coordenadas + 1 duração + 5 descritores geométricos.
#define EF_N_FEATURES     38

// Limite máximo de leituras que podem ser processadas.
#define EF_MAX_AMOSTRAS   48

// Escala utilizada para normalizar as distâncias dos sensores.
// Divide os valores em centímetros por 50.
#define EF_ESCALA_CM      50.0

// Duração total da janela de aquisição, em segundos.
// Utilizada para normalizar a duração do movimento.
#define EF_JANELA_S       3.0

// Quantidade de amostras analisadas em cada janela
// durante a detecção de movimento.
#define EF_JANELA_MOV     8

// Deslocamento mínimo, em centímetros, para considerar
// que existe movimento nos dados.
#define EF_DESLOC_MIN_CM  3.0

// Pequeno valor adicionado ao limiar para evitar
// decisões instáveis em valores muito próximos do limite.
#define EF_EPS_LIMIAR     0.0001

// Quantidade de amostras adicionadas antes e depois
// do trecho identificado como movimento.
#define EF_MARGEM         1

// Quantidade mínima de amostras necessárias para processar
// uma sequência.
#define EF_MIN_AMOSTRAS   8

// Fração mínima de leituras válidas exigida em cada sensor.
// Exemplo: 0.70 significa que pelo menos 70% das leituras
// precisam ser válidas.
#define EF_FRACAO_VALIDA  0.70

// Valor pequeno utilizado para evitar divisões por zero
// ou por denominadores muito próximos de zero.
#define EF_EPS_DESC       0.001

// Uma leitura completa dos dois sensores.
// tempo_ms registra quando a leitura foi realizada.
// d1 e d2 armazenam as distâncias medidas pelos sensores.
struct LeituraSensor {
    uint32_t tempo_ms;
    float d1;
    float d2;
};

// ============================================================
// MEDIANA DE TRES VALORES
// ============================================================

// Calcula a mediana de três valores.
//
// A mediana é o valor central após ordenar os três números.
// Ela é útil para reduzir ruídos pontuais sem suavizar
// excessivamente os dados, como pode acontecer com uma média.
static double mediana3Valores(double a, double b, double c) {
    // Primeira comparação: garante que a seja menor ou igual a b.
    if (a > b) {
        double temp = a;
        a = b;
        b = temp;
    }

    // Segunda comparação: garante que b seja menor ou igual a c.
    if (b > c) {
        double temp = b;
        b = c;
        c = temp;
    }

    // Terceira comparação: garante a ordenação dos dois primeiros.
    if (a > b) {
        double temp = a;
        a = b;
        b = temp;
    }

    // Após as comparações, b contém o valor intermediário.
    return b;
}

// Aplica um filtro de mediana com janela de três amostras.
//
// Para cada posição, considera:
// - A amostra anterior;
// - A amostra atual;
// - A próxima amostra.
//
// Nas extremidades, repete o primeiro ou o último valor,
// pois não existem amostras fora dos limites do vetor.
static void aplicarMediana3(
    const double entrada[],
    double saida[],
    int n
) {
    for (int i = 0; i < n; i++) {
        double a = entrada[(i > 0) ? i - 1 : 0];
        double b = entrada[i];
        double c = entrada[(i < n - 1) ? i + 1 : n - 1];

        // Substitui a amostra atual pela mediana da janela.
        saida[i] = mediana3Valores(a, b, c);
    }
}

// ============================================================
// INTERPOLACAO DAS LEITURAS INVALIDAS
// ============================================================

// Prepara os dados dos sensores antes da extração de características.
//
// Leituras menores ou iguais a zero são consideradas inválidas.
// Essas leituras são substituídas por valores estimados a partir
// das amostras válidas mais próximas.
//
// Retorna false caso a quantidade de leituras válidas seja
// insuficiente em qualquer um dos sensores.
static bool limparLeituras(
    const LeituraSensor dados[],
    int n,
    double x[],
    double y[]
) {
    // Contadores de leituras válidas para cada sensor.
    int validasX = 0;
    int validasY = 0;

    // Separa os dados dos dois sensores em vetores independentes.
    for (int i = 0; i < n; i++) {
        x[i] = dados[i].d1;
        y[i] = dados[i].d2;

        // Valores positivos são considerados leituras válidas.
        if (x[i] > 0) validasX++;
        if (y[i] > 0) validasY++;
    }

    // Verifica se cada sensor possui pelo menos 70% de leituras válidas.
    // Se algum deles não atingir esse percentual, a sequência é rejeitada.
    if ((double)validasX / n < EF_FRACAO_VALIDA ||
        (double)validasY / n < EF_FRACAO_VALIDA) {
        return false;
    }

    // Interpola os valores invalidos de cada sensor.
    // eixo == 0 representa o sensor X; eixo == 1 representa o sensor Y.
    for (int eixo = 0; eixo < 2; eixo++) {

        // Seleciona o vetor correspondente ao sensor analisado.
        double *v = (eixo == 0) ? x : y;

        for (int i = 0; i < n; i++) {

            // Se a leitura já é válida, não precisa ser alterada.
            if (v[i] > 0) continue;

            // Procura a leitura válida mais próxima antes e depois
            // da posição atual.
            int anterior = i - 1;
            int posterior = i + 1;

            // Caminha para trás até encontrar uma leitura válida
            // ou chegar ao início do vetor.
            while (anterior >= 0 && v[anterior] <= 0) {
                anterior--;
            }

            // Caminha para frente até encontrar uma leitura válida
            // ou chegar ao final do vetor.
            while (posterior < n && v[posterior] <= 0) {
                posterior++;
            }

            // Caso não exista leitura válida anterior,
            // utiliza a próxima leitura válida encontrada.
            if (anterior < 0) {
                v[i] = v[posterior];
            }
            // Caso não exista leitura válida posterior,
            // utiliza a última leitura válida anterior.
            else if (posterior >= n) {
                v[i] = v[anterior];
            }
            // Quando existem leituras válidas dos dois lados,
            // calcula um valor intermediário por interpolação linear.
            else {
                // Instantes das duas leituras válidas e da leitura inválida.
                double t0 = dados[anterior].tempo_ms;
                double t1 = dados[posterior].tempo_ms;
                double ti = dados[i].tempo_ms;

                // Calcula a posição relativa da leitura inválida
                // entre os dois instantes conhecidos.
                double proporcao = (ti - t0) / (t1 - t0);

                // Estima a distância considerando a variação linear
                // entre as duas leituras válidas.
                v[i] = v[anterior] +
                       proporcao * (v[posterior] - v[anterior]);
            }
        }
    }

    // Todos os dados foram considerados utilizáveis após a limpeza.
    return true;
}

// ============================================================
// DETECCAO DO TRECHO COM MOVIMENTO
// ============================================================

// Identifica o intervalo em que ocorreu movimento.
//
// A função utiliza janelas deslizantes de EF_JANELA_MOV amostras.
// Dentro de cada janela, calcula a variação máxima de cada sensor.
//
// Se a variação ultrapassar o deslocamento mínimo, a janela
// é considerada ativa.
//
// i0 e i1 indicam os limites do trecho selecionado.
// i1 representa o limite final exclusivo do intervalo.
//
// Retorna true quando encontra movimento e false caso contrário.
static bool detectarMovimento(
    const double x[],
    const double y[],
    int n,
    int &i0,
    int &i1
) {
    // Vetores auxiliares para armazenar os dados filtrados.
    double mx[EF_MAX_AMOSTRAS];
    double my[EF_MAX_AMOSTRAS];

    // Remove ruídos pontuais antes de procurar o movimento.
    aplicarMediana3(x, mx, n);
    aplicarMediana3(y, my, n);

    // Não é possível analisar uma janela maior que a quantidade
    // de amostras disponíveis.
    if (n < EF_JANELA_MOV) {
        return false;
    }

    // Guarda a primeira e a última janela que apresentaram movimento.
    // O valor -1 indica que nenhuma janela ativa foi encontrada.
    int primeiraAtiva = -1;
    int ultimaAtiva = -1;

    // Desliza uma janela de tamanho EF_JANELA_MOV pelos dados.
    for (int i = 0; i <= n - EF_JANELA_MOV; i++) {

        // Inicializa os mínimos e máximos com o primeiro valor da janela.
        double minX = mx[i];
        double maxX = mx[i];

        double minY = my[i];
        double maxY = my[i];

        // Percorre as demais amostras da janela para encontrar
        // os valores mínimo e máximo de cada sensor.
        for (int j = 1; j < EF_JANELA_MOV; j++) {

            if (mx[i + j] < minX) minX = mx[i + j];
            if (mx[i + j] > maxX) maxX = mx[i + j];

            if (my[i + j] < minY) minY = my[i + j];
            if (my[i + j] > maxY) maxY = my[i + j];
        }

        // Calcula a amplitude de variação de cada sensor na janela.
        double deslocX = maxX - minX;
        double deslocY = maxY - minY;

        // Considera o maior deslocamento entre os dois sensores.
        double desloc = (deslocX > deslocY)
                        ? deslocX : deslocY;

        // A janela é considerada ativa se o deslocamento ultrapassar
        // o limiar mínimo, acrescido de uma pequena margem numérica.
        if (desloc > EF_DESLOC_MIN_CM + EF_EPS_LIMIAR) {

            // Registra a primeira janela ativa encontrada.
            if (primeiraAtiva < 0) {
                primeiraAtiva = i;
            }

            // Atualiza a última janela ativa.
            ultimaAtiva = i;
        }
    }

    // Sem movimento: mantem a janela inteira.
    // Isso permite representar a classe "nenhum".
    if (primeiraAtiva < 0) {
        i0 = 0;
        i1 = n;
        return false;
    }

    // Retrocede uma amostra em relação ao início do movimento,
    // respeitando o limite inicial do vetor.
    i0 = primeiraAtiva - EF_MARGEM;

    if (i0 < 0) {
        i0 = 0;
    }

    // Avança até o final da última janela ativa e adiciona
    // uma amostra de margem para preservar o contexto do movimento.
    i1 = ultimaAtiva + EF_JANELA_MOV + EF_MARGEM;

    // Garante que o limite final não ultrapasse a quantidade de amostras.
    if (i1 > n) {
        i1 = n;
    }

    // Movimento detectado e intervalo delimitado com sucesso.
    return true;
}

// ============================================================
// INTERPOLACAO TEMPORAL
// ============================================================

// Estima o valor de uma variável em um instante específico.
//
// Recebe:
// - tempos: instantes das amostras conhecidas;
// - valores: valores associados a esses instantes;
// - n: quantidade de amostras;
// - alvo: instante em que desejamos estimar o valor.
//
// Utiliza interpolação linear entre as duas amostras que
// delimitam o instante desejado.
static double interpolarTempo(
    const double tempos[],
    const double valores[],
    int n,
    double alvo
) {
    // Se o instante solicitado estiver antes do primeiro registro,
    // retorna o primeiro valor disponível.
    if (alvo <= tempos[0]) {
        return valores[0];
    }

    // Se estiver depois do último registro,
    // retorna o último valor disponível.
    if (alvo >= tempos[n - 1]) {
        return valores[n - 1];
    }

    // Procura o intervalo que contém o instante solicitado.
    int i = 0;

    while (i < n - 1 && tempos[i + 1] < alvo) {
        i++;
    }

    // Calcula a posição relativa do instante alvo dentro do intervalo.
    double proporcao =
        (alvo - tempos[i]) / (tempos[i + 1] - tempos[i]);

    // Estima o valor por interpolação linear.
    return valores[i] +
           proporcao * (valores[i + 1] - valores[i]);
}

// ============================================================
// EXTRACAO DAS 38 CARACTERISTICAS
// ============================================================

// Função principal do pré-processamento.
//
// Recebe as leituras dos dois sensores e transforma a sequência
// em um vetor com 38 características, que será utilizado como
// entrada da rede neural.
//
// A função executa as seguintes etapas:
// 1. Valida e limpa as leituras;
// 2. Detecta e recorta o trecho com movimento;
// 3. Cria uma referência temporal relativa;
// 4. Reamostra a trajetória em 16 pontos;
// 5. Normaliza as coordenadas e a duração;
// 6. Calcula cinco descritores geométricos.
//
// O parâmetro movimentoDetectado é opcional.
// Quando fornecido, informa se houve movimento na sequência.
static bool extrairFeatures(
    const LeituraSensor dados[],
    int n,
    float features[EF_N_FEATURES],
    bool *movimentoDetectado = nullptr
) {
    // Rejeita sequências menores que o mínimo ou maiores
    // que a capacidade máxima de processamento.
    if (n < EF_MIN_AMOSTRAS || n > EF_MAX_AMOSTRAS) {
        return false;
    }

    // Vetores que armazenarão as distâncias dos sensores
    // após a limpeza e interpolação.
    double x[EF_MAX_AMOSTRAS];
    double y[EF_MAX_AMOSTRAS];

    // 1. Limpeza e interpolacao
    // Interrompe o processamento se houver dados insuficientes.
    if (!limparLeituras(dados, n, x, y)) {
        return false;
    }

    // 2. Detectar e recortar movimento
    // Inicialmente, considera toda a sequência como o trecho válido.
    int i0 = 0;
    int i1 = n;

    // Tenta identificar o intervalo em que ocorreu movimento.
    bool movimento = detectarMovimento(x, y, n, i0, i1);

    // Se o chamador forneceu o ponteiro, registra o resultado
    // da detecção para que ele possa ser consultado externamente.
    if (movimentoDetectado != nullptr) {
        *movimentoDetectado = movimento;
    }

    // Calcula a quantidade de amostras presentes no trecho selecionado.
    int quantidade = i1 - i0;

    // Mesmo após o recorte, o trecho precisa ter amostras suficientes.
    if (quantidade < EF_MIN_AMOSTRAS) {
        return false;
    }

    // 3. Criar tempos relativos ao inicio do trecho
    // Os vetores auxiliares armazenam apenas o trecho selecionado.
    double tempos[EF_MAX_AMOSTRAS];
    double trechoX[EF_MAX_AMOSTRAS];
    double trechoY[EF_MAX_AMOSTRAS];

    // Define o instante inicial do trecho como referência temporal.
    double tempoInicial = dados[i0].tempo_ms;

    for (int i = 0; i < quantidade; i++) {

        // Converte o índice relativo para o índice original dos dados.
        int origem = i0 + i;

        // Subtrai o instante inicial para que o primeiro tempo seja zero.
        tempos[i] =
            (double)dados[origem].tempo_ms - tempoInicial;

        // Copia as distâncias correspondentes ao trecho selecionado.
        trechoX[i] = x[origem];
        trechoY[i] = y[origem];
    }

    // A duração é a diferença entre o primeiro e o último instante.
    double duracaoMs = tempos[quantidade - 1];

    // Uma duração nula ou negativa impossibilita a interpolação temporal.
    if (duracaoMs <= 0) {
        return false;
    }

    // 4. Reamostrar em 16 pontos igualmente espacados
    // Os sensores podem gerar leituras em intervalos variáveis.
    // A reamostragem transforma a sequência em uma quantidade fixa
    // de pontos, facilitando a entrada na rede neural.
    double ptsX[EF_N_PONTOS];
    double ptsY[EF_N_PONTOS];

    for (int i = 0; i < EF_N_PONTOS; i++) {

        // Gera uma proporção entre 0 e 1 ao longo da trajetória.
        double proporcao = (double)i / (EF_N_PONTOS - 1);

        // Converte a proporção em um instante dentro da duração do trecho.
        double alvo = proporcao * duracaoMs;

        // Estima a posição do sensor X no instante desejado.
        double px = interpolarTempo(
            tempos, trechoX, quantidade, alvo
        );

        // Estima a posição do sensor Y no mesmo instante.
        double py = interpolarTempo(
            tempos, trechoY, quantidade, alvo
        );

        // Normaliza as coordenadas dividindo pela escala em centímetros.
        ptsX[i] = px / EF_ESCALA_CM;
        ptsY[i] = py / EF_ESCALA_CM;
    }

    // 5. Primeiras 32 caracteristicas: x0,y0,...,x15,y15
    // Cada um dos 16 pontos possui duas coordenadas.
    // Portanto, são 16 * 2 = 32 características.
    int k = 0;

    for (int i = 0; i < EF_N_PONTOS; i++) {
        // Armazena as coordenadas de forma intercalada:
        // X do ponto 0, Y do ponto 0, X do ponto 1, Y do ponto 1...
        features[k++] = (float)ptsX[i];
        features[k++] = (float)ptsY[i];
    }

    // 6. Duracao normalizada
    // Converte a duração de milissegundos para segundos
    // e divide pela duração total esperada da janela.
    double duracao = duracaoMs / 1000.0 / EF_JANELA_S;

    // Armazena a duração como a 33ª característica.
    features[k++] = (float)duracao;

    // 7. Descritores geometricos
    // As cinco características restantes resumem propriedades
    // geométricas da trajetória, complementando as coordenadas.

    // Inicializa os limites da trajetória com o primeiro ponto.
    double minX = ptsX[0];
    double maxX = ptsX[0];

    double minY = ptsY[0];
    double maxY = ptsY[0];

    // Comprimento acumulado da trajetória.
    double caminho = 0.0;

    // Distância em linha reta entre o primeiro e o último ponto.
    double deslocamento = 0.0;

    // Acumuladores utilizados para calcular o descritor de giro.
    double somaCruzada = 0.0;
    double somaProdutos = 0.0;

    // Cada trajetória de 16 pontos possui 15 segmentos.
    // comp armazena o comprimento de cada segmento.
    // dx e dy armazenam suas variações em cada eixo.
    double comp[EF_N_PONTOS - 1];
    double dx[EF_N_PONTOS - 1];
    double dy[EF_N_PONTOS - 1];

    // Percorre todos os pontos para encontrar os extremos
    // da trajetória nos eixos X e Y.
    for (int i = 0; i < EF_N_PONTOS; i++) {

        if (ptsX[i] < minX) minX = ptsX[i];
        if (ptsX[i] > maxX) maxX = ptsX[i];

        if (ptsY[i] < minY) minY = ptsY[i];
        if (ptsY[i] > maxY) maxY = ptsY[i];
    }

    // Calcula os vetores de deslocamento entre pontos consecutivos.
    for (int i = 0; i < EF_N_PONTOS - 1; i++) {

        // Variação horizontal e vertical entre dois pontos.
        dx[i] = ptsX[i + 1] - ptsX[i];
        dy[i] = ptsY[i + 1] - ptsY[i];

        // Distância euclidiana do segmento:
        // raiz quadrada da soma dos quadrados das variações.
        comp[i] = sqrt(dx[i] * dx[i] + dy[i] * dy[i]);

        // Soma os comprimentos dos segmentos para obter
        // o comprimento total percorrido pela trajetória.
        caminho += comp[i];
    }

    // Calcula o deslocamento direto entre o ponto inicial
    // e o ponto final, independentemente do caminho percorrido.
    deslocamento = sqrt(
        pow(ptsX[EF_N_PONTOS - 1] - ptsX[0], 2) +
        pow(ptsY[EF_N_PONTOS - 1] - ptsY[0], 2)
    );

    // Calcula a soma dos produtos vetoriais entre segmentos consecutivos.
    // O sinal indica o sentido predominante das mudanças de direção.
    for (int i = 0; i < EF_N_PONTOS - 2; i++) {

        // Produto vetorial em duas dimensões.
        // Seu sinal permite distinguir sentidos de rotação.
        somaCruzada +=
            dx[i] * dy[i + 1] -
            dy[i] * dx[i + 1];

        // Produto dos comprimentos de segmentos consecutivos.
        // Será utilizado para normalizar o descritor de giro.
        somaProdutos += comp[i] * comp[i + 1];
    }

    // Largura: extensão total da trajetória no eixo X.
    // Altura: extensão total da trajetória no eixo Y.
    double largura = maxX - minX;
    double altura = maxY - minY;

    // Fechamento: relação entre o deslocamento direto
    // e o comprimento total do caminho.
    //
    // Valores próximos de 1 indicam uma trajetória mais direta.
    // Valores menores indicam que o caminho percorrido foi
    // maior em relação à distância entre os extremos.
    //
    // O epsilon evita divisão por zero em trajetórias sem comprimento.
    double fechamento =
        deslocamento / ((caminho > EF_EPS_DESC)
                        ? caminho : EF_EPS_DESC);

    // Giro: descritor baseado na soma dos produtos vetoriais
    // entre segmentos consecutivos, normalizada pelos comprimentos.
    //
    // O sinal representa o sentido predominante das mudanças
    // de direção; o valor também depende da intensidade dessas mudanças.
    // O epsilon evita uma divisão por denominador muito pequeno.
    double giro =
        somaCruzada / ((somaProdutos > EF_EPS_DESC)
                       ? somaProdutos : EF_EPS_DESC);

    // Armazena as cinco características geométricas finais:
    // 34ª: largura;
    // 35ª: altura;
    // 36ª: comprimento do caminho dividido por 2;
    // 37ª: relação de fechamento;
    // 38ª: descritor de giro.
    features[k++] = (float)largura;
    features[k++] = (float)altura;
    features[k++] = (float)(caminho / 2.0);
    features[k++] = (float)fechamento;
    features[k++] = (float)giro;

    // Confirma que exatamente 38 características foram preenchidas.
    return (k == EF_N_FEATURES);
}
