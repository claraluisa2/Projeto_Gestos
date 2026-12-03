
/*
 * gestos_nn.h - motor de inferência da rede 38 -> 16 -> 4, só com inteiros.
 * Usa as tabelas e macros de model.h. Faz as mesmas contas de logits_int8()
 * do treinar_exportar.py (bit a bit).
 *
 *   entrada : int8[GNN_N_ENTRADA]  (feature * 64, arredondada)
 *   oculta  : acc = B1[i] + sum(W1[i][j] * x[j]);  ReLU;
 *             h = (acc * M1 + 2^(SHIFT1-1)) >> SHIFT1  (int64), limitado a 127
 *   saída   : y[k] = B2[k] + sum(W2[k][i] * h[i])
 *   classe  : índice do maior y (empate fica com o menor índice)
 *   margem  : maior y - segundo maior y (quanto maior, mais confiante)
 */
#pragma once

#include <stdint.h>
#include "model.h"

// ============================================================
// CLASSIFICACAO COM REDE NEURAL QUANTIZADA
// ============================================================

// Executa a inferência da rede neural utilizando operações inteiras.
//
// Entrada:
//   x       - vetor com as características já quantizadas para int8.
//   margem  - ponteiro opcional para armazenar a diferença entre
//             o maior e o segundo maior logit.
//
// Retorno:
//   Índice da classe com maior pontuação.
//
// Arquitetura:
//   38 entradas -> 16 neurônios na camada oculta -> 4 saídas.
//
// A implementação utiliza os pesos, vieses e parâmetros de escala
// exportados pelo treinamento e definidos em model.h.
static inline int gnn_classificar(const int8_t *x, int32_t *margem) {

    // Vetor que armazenará as ativações da camada oculta.
    // Cada neurônio possui uma ativação representada por int8_t.
    int8_t h[GNN_N_OCULTA];

    // ========================================================
    // 1. CAMADA OCULTA
    // ========================================================

    // Calcula a saída de cada neurônio da camada oculta.
    for (int i = 0; i < GNN_N_OCULTA; i++) {

        // Inicializa o acumulador com o viés (bias) do neurônio.
        // O bias desloca o resultado da soma ponderada.
        int32_t acc = GNN_B1[i];

        // Soma o produto de cada entrada pelo peso correspondente.
        // Essa operação representa a combinação linear:
        // acc = bias + (peso1 * entrada1) + ... + (pesoN * entradaN).
        for (int j = 0; j < GNN_N_ENTRADA; j++)
            acc += (int32_t)GNN_W1[i][j] * (int32_t)x[j];

        // Aplica a função de ativação ReLU (Rectified Linear Unit).
        // Valores negativos são substituídos por zero.
        // Valores positivos permanecem inalterados.
        if (acc < 0) acc = 0;                                   // ReLU

        // Reescala o acumulador para a representação quantizada
        // utilizada nas ativações da camada oculta.
        //
        // GNN_M1 e GNN_SHIFT1 são parâmetros de quantização
        // exportados durante o treinamento.
        //
        // A multiplicação é realizada em int64_t para evitar
        // overflow durante a operação intermediária.
        //
        // O termo 2^(SHIFT1-1) adiciona um ajuste de arredondamento
        // antes do deslocamento de bits para a direita.
        int64_t v = ((int64_t)acc * (int64_t)GNN_M1
                     + ((int64_t)1 << (GNN_SHIFT1 - 1))) >> GNN_SHIFT1;

        // Armazena a ativação como int8_t.
        // Como int8_t representa valores de -128 a 127,
        // limita o resultado máximo a 127.
        h[i] = (int8_t)(v > 127 ? 127 : v);
    }

    // ========================================================
    // 2. CAMADA DE SAÍDA
    // ========================================================

    // Inicializa as duas maiores pontuações com o menor
    // valor possível para um inteiro de 32 bits.
    //
    // melhor: maior pontuação encontrada até o momento.
    // segundo: segunda maior pontuação encontrada.
    int32_t melhor = INT32_MIN, segundo = INT32_MIN;

    // Guarda o índice da classe vencedora.
    // Inicialmente, considera a primeira classe.
    int classe = 0;

    // Calcula a pontuação (logit) de cada classe de saída.
    for (int k = 0; k < GNN_N_SAIDA; k++) {

        // Inicializa a pontuação da classe com seu respectivo bias.
        int32_t y = GNN_B2[k];

        // Multiplica as ativações da camada oculta pelos pesos
        // que conectam cada neurônio à classe atual.
        //
        // O resultado é somado ao bias para produzir o logit.
        for (int i = 0; i < GNN_N_OCULTA; i++)
            y += (int32_t)GNN_W2[k][i] * (int32_t)h[i];

        // Verifica se a pontuação atual é a maior encontrada.
        if (y > melhor)       {

            // A antiga maior pontuação passa a ser a segunda maior.
            segundo = melhor;

            // Atualiza a maior pontuação.
            melhor = y;

            // Registra o índice da classe que obteve essa pontuação.
            classe = k;
        }

        // Caso não seja a maior, verifica se é a segunda maior.
        else if (y > segundo) {
            segundo = y;
        }
    }

    // ========================================================
    // 3. CALCULO DA MARGEM DE CONFIANCA
    // ========================================================

    // Se o ponteiro margem não for nulo, armazena a diferença
    // entre a maior e a segunda maior pontuação.
    //
    // Uma margem maior indica que a classe vencedora ficou
    // mais distante da segunda colocada.
    //
    // A conversão para int64_t antes da subtração evita
    // overflow durante o cálculo da diferença.
    if (margem) *margem = (int32_t)((int64_t)melhor - (int64_t)segundo);

    // Retorna o índice da classe com a maior pontuação.
    // Como a comparação utiliza > e não >=, em caso de empate
    // permanece a classe de menor índice.
    return classe;
}
