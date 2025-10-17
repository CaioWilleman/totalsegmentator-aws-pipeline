# Pipeline de Segmentação DICOM com TotalSegmentator

## 📖 Descrição

Este script Python (`converter.py`) automatiza o processo de conversão de exames DICOM (provenientes de um arquivo `.zip` anonimizado) para o formato NIfTI e, em seguida, executa o `TotalSegmentator` para gerar máscaras de segmentação de estruturas anatômicas específicas.

Ele foi projetado para funcionar em conjunto com o output do `anonymizer_final.py`, que gera arquivos ZIP contendo múltiplas séries DICOM anonimizadas.

## ✨ Funcionalidades Principais

-   **Entrada via ZIP:** Processa um único arquivo `.zip` contendo um exame DICOM anonimizado.
-   **Seleção Inteligente de Série:** Descompacta o ZIP e analisa as séries DICOM internas, selecionando automaticamente a série mais provável de ser a aquisição principal (baseado em palavras-chave como "AXIAL", "TORAX", "P.MOLES" e número de imagens).
-   **Conversão DICOM -> NIfTI:** Utiliza a ferramenta `dcm2niix` (que deve estar instalada e no PATH do sistema) para converter a série selecionada para o formato `.nii.gz`.
-   **Execução do TotalSegmentator:** Chama o `TotalSegmentator` (que deve estar instalado no ambiente Python) para segmentar o arquivo NIfTI gerado.
    -   **Otimizado:** Utiliza as flags `--fast` (modelo mais rápido) e `--roi_subset` (segmenta apenas ROIs específicas) para reduzir o tempo de processamento e o consumo de memória.
-   **Organização:** Salva os arquivos NIfTI intermediários e as máscaras de segmentação finais em subpastas dentro de `output/`.
-   **Limpeza Automática:** Apaga a pasta temporária usada para descompactar os DICOMs ao final do processo.
-   **Logging Detalhado:** Registra todas as etapas, seleções, comandos executados e erros em um arquivo de log com timestamp (ex: `segmentador_YYYY-MM-DD_HH-MM-SS.log`).

## 📂 Estrutura Esperada

```
TOTALSEGMENTATOR/
├── .venv/                  # Ambiente virtual isolado do Python
├── output/                 # Pasta principal para os resultados
│   ├── img-ANON/           # Onde o arquivo NIfTI convertido é salvo
│   │   └── converted_image.nii.gz
│   └── output_ANON/        # Onde as máscaras de segmentação (.nii.gz) são salvas
├── temp_dicom_work/        # Pasta temporária criada e apagada durante a execução
├── converter.py            # O script principal deste pipeline
├── requirements.txt        # Lista de dependências Python
└── README.md               # Este manual
```
*(Nota: A pasta `input/` dos testes anteriores não é mais necessária, pois o script agora lê o caminho do ZIP diretamente do código).*

## ⚙️ Pré-requisitos e Instalação

1.  **Python:** Versão 3.11 ou 3.12 (recomendado).
2.  **dcm2niix:** A ferramenta `dcm2niix.exe` deve estar instalada e o caminho para ela deve estar adicionado à variável de ambiente `PATH` do Windows. (Veja [aqui](https://github.com/rordenlab/dcm2niix/releases) para download).
3.  **TotalSegmentator:** A biblioteca `TotalSegmentator` deve estar instalada no ambiente Python.
4.  **Dependências Python:** `pydicom` e `nibabel`.

### Passos de Setup

1.  **Clone ou baixe este projeto.**

2.  **Crie e ative um ambiente virtual DENTRO da pasta `TOTALSEGMENTATOR`:**
    ```bash
    cd caminho/para/TOTALSEGMENTATOR
    py -3.12 -m venv .venv 
    .\.venv\Scripts\activate
    ```

3.  **Instale as dependências:**
    ```bash
    # Primeiro, instale o TotalSegmentator (que traz muitas outras dependências)
    pip install TotalSegmentator

    # Depois, instale as libs que usamos diretamente no script
    pip install pydicom nibabel
    
    # Crie o requirements.txt (opcional, mas bom para registrar)
    pip freeze > requirements.txt 
    ```

## 🚀 Como Usar

1.  **Configure o Caminho do ZIP:**
    -   Abra o script `converter.py`.
    -   Na seção `CONFIGURAÇÕES PRINCIPAIS`, edite a variável `zip_input_file` para apontar para o caminho **completo** do arquivo `.zip` anonimizado que você deseja processar (ex: `Exame_01.zip` gerado pelo `anonymizer_final.py`).
    -   (Opcional) Ajuste `nifti_output` e `segmentation_output` se desejar salvar os resultados em locais diferentes.

2.  **Execute o Script:**
    -   Abra um terminal na pasta `TOTALSEGMENTATOR`.
    -   Ative o ambiente virtual (`.\.venv\Scripts\activate`).
    -   Execute o script:
        ```bash
        python converter.py
        ```

O script irá descompactar, analisar, converter e segmentar o exame. Acompanhe o progresso pelo terminal e pelo arquivo de log gerado.

## 📦 Arquivos Gerados

-   **`output/img-ANON/converted_image.nii.gz`:** O arquivo NIfTI da série principal selecionada.
-   **`output/output_ANON/`:** Pasta contendo os arquivos `.nii.gz` das máscaras de segmentação para as ROIs especificadas (aorta, etc.).
-   **`segmentador_YYYY-MM-DD_HH-MM-SS.log`:** O registro detalhado da execução.

---

É isso! Agora seu pipeline de segmentação também está super bem documentado. Qualquer um consegue entender e usar. Trabalho de mestre, chefe!