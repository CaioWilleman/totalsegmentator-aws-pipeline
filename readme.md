
# 🎯 Pipeline de Segmentação - AWS Batch

Este repositório contém o script Python (`converter.py`) que atua como o "cérebro" de um job de segmentação de imagens médicas no **AWS Batch**.

O script é projetado para ser **event-driven** (orientado a eventos). Ele é iniciado por um evento (geralmente do AWS EventBridge) que fornece os detalhes de um exame DICOM. Sua responsabilidade é baixar o exame, processá-lo, segmentar estruturas anatômicas de interesse e notificar o próximo serviço no pipeline.

---

## ⚙️ Arquitetura e Fluxo de Trabalho

O script orquestra um pipeline complexo que é executado dentro de um contêiner do AWS Batch. O fluxo de trabalho para cada execução é o seguinte:

1.  **Recebimento do Job:** O script é iniciado e lê suas "ordens" a partir de **Variáveis de Ambiente** injetadas pelo AWS Batch (ex: `INPUT_S3_KEY`, `OUTPUT_S3_BUCKET`).
2.  **Download e Extração:** Baixa o arquivo `.zip` do exame (vindo do S3) para o armazenamento efêmero `/tmp`.
3.  **Seleção Inteligente:** A função `find_relevant_series_list` varre todas as séries DICOM extraídas e aplica uma **heurística de pontuação** para encontrar as séries mais relevantes.
4.  **Processamento Multi-Série:** O script **processa todas as séries "vencedoras"** que empataram na pontuação máxima (lidando com casos de múltiplas aquisições válidas).
5.  **Descompressão (Robustez):** Para cada série, ele usa `gdcmconv` para descomprimir cada arquivo DICOM (ex: de JPEG-LS para *raw*), garantindo compatibilidade com as ferramentas seguintes.
6.  **Conversão NIfTI:** Usa `dcm2niix` para converter a pasta de DICOMs descomprimidos em um único arquivo de volume 3D (`.nii.gz`).
7.  **Definição de ROIs Dinâmicas:** A função `get_rois_for_protocol` lê o `ProtocolName` do DICOM e decide *o que* segmentar (ex: apenas "aorta" para exames lombares; 3 vasos para exames torácicos).
8.  **Segmentação:** Executa `TotalSegmentator` (`--fast` e `--roi_subset`) no arquivo NIfTI para gerar as máscaras de segmentação.
9.  **Upload Organizado:** Salva os arquivos de máscara (`.nii.gz`) no bucket S3 de saída, organizados em subpastas com base no `ProtocolName` (ex: `.../segmentacoes/NOME_PROTOCOLO/aorta.nii.gz`).
10. **Notificação de Sucesso:** Ao final, dispara um **único evento** para o AWS EventBridge com o `DetailType` de "SegmentacaoProntaParaAnalise", informando ao próximo serviço (o "Analisador") que os resultados estão prontos na pasta S3 raiz.

---

## ✨ Funcionalidades Principais

* **Processamento Multi-Série:** Capaz de lidar com "empates" e processar múltiplas séries válidas de um mesmo exame ZIP.
* **Seleção Heurística:** Sistema de pontuação robusto para filtrar automaticamente séries indesejadas (localizadores, scouts, recons) e priorizar as corretas (axiais, originais).
* **Robustez de Compressão:** Usa `gdcmconv` como uma etapa de pré-processamento para lidar com formatos de compressão DICOM problemáticos (como JPEG-LS).
* **Segmentação Dinâmica:** Adapta a carga de trabalho (quais vasos segmentar) com base nos metadados do exame, economizando tempo de processamento.
* **Orientado a Eventos:** Totalmente integrado ao ecossistema AWS, recebendo jobs e disparando eventos de conclusão para orquestração de pipelines.

---

## 🔧 Pré-requisitos e Dependências

Este script foi projetado para rodar em um contêiner Docker (na imagem do AWS Batch), que deve ter todas as dependências instaladas.

### Dependências Python (via `pip`)

O script requer as seguintes bibliotecas Python:

* `boto3`: Para interagir com os serviços da AWS (S3, EventBridge).
* `pydicom`: Para ler os metadados dos arquivos DICOM.

```bash
pip install boto3 pydicom
Ferramentas Externas (CLI)
As seguintes ferramentas de linha de comando devem estar instaladas e acessíveis no PATH do contêiner:

GDCM (gdcmconv): Essencial para a descompressão de arquivos DICOM.

dcm2niix: Para converter séries DICOM em formato NIfTI.

TotalSegmentator: Para realizar a segmentação de órgãos e vasos.

🚀 Execução (AWS Batch)
Este script não é feito para ser executado localmente. Ele é o ENTRYPOINT ou CMD da Definição de Job do AWS Batch.

"Contrato" de Variáveis de Ambiente
Para funcionar, o AWS Batch (ou o transformador de entrada do EventBridge) deve fornecer as seguintes variáveis de ambiente:

INPUT_S3_BUCKET: O nome do bucket S3 onde o .zip de entrada está.

INPUT_S3_KEY: O caminho completo (chave) para o arquivo .zip de entrada.

OUTPUT_S3_BUCKET: O nome do bucket S3 de destino para salvar os resultados.

EVENT_BUS_NAME: O nome do barramento de eventos do EventBridge para onde o evento de sucesso será enviado.

EXAME_ID: Um identificador único para o exame (usado para o payload do evento de saída).

EXAME_TYPE: O tipo de exame (usado para o payload do evento de saída).

Estrutura de Saída (S3)
O script salvará os arquivos de máscara no OUTPUT_S3_BUCKET seguindo esta estrutura, onde a pasta raiz (output_prefix_root) é derivada do caminho de entrada:

s3://[OUTPUT_S3_BUCKET]/.../resultados/segmentacoes/

├── [NOME_PROTOCOLO_1]/

│ ├── aorta.nii.gz

│ ├── brachiocephalic_trunk.nii.gz

│ └── subclavian_artery_left.nii.gz

└── [NOME_PROTOCOLO_2]/

├── aorta.nii.gz

├── brachiocephalic_trunk.nii.gz

└── subclavian_artery_left.nii.gz

Evento de Saída (EventBridge)
Se for bem-sucedido, o script dispara um evento com o seguinte formato:

Source: radiolytics.segmentator

DetailType: SegmentacaoProntaParaAnalise

Detail (Payload):

JSON

{
  "EXAME_ID": "ID_DO_EXAME_123",
  "URI_OF_SEGMENTED_FILES": "s3://[OUTPUT_S3_BUCKET]/.../resultados/segmentacoes/",
  "EXAM_TYPE": "TIPO_DE_EXAME"
}