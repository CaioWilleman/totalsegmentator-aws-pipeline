# 🧠 TotalSegmentator Pipeline — AWS Batch

Pipeline serverless para **segmentação automática de estruturas vasculares** em exames de imagem médica (DICOM), executado via AWS Batch com orquestração por EventBridge e armazenamento no S3.

---

## 📸 Resultados

<p align="center">
  <img src="docs/segmentacao_3d.jpeg" width="600" alt="Aorta segmentada em 3D Slicer — output do pipeline"/>
  <br><em>Aorta segmentada (verde) visualizada no 3D Slicer — output gerado pelo pipeline</em>
</p>

<p align="center">
  <img src="docs/resultados.png" width="500" alt="Distribuição de achados vasculares — 364 exames processados"/>
  <br><em>Distribuição de achados em 364 exames processados: 22% aneurisma, 34% ectasia, 44% normal</em>
</p>

---

## 🎯 O que faz

Recebe um exame DICOM anonimizado no S3, converte para o formato volumétrico NIfTI e aplica o modelo de ML **TotalSegmentator** para segmentar automaticamente estruturas vasculares como aorta, tronco braquiocefálico e artéria subclávia.

```
S3 (input)
  └── cliente_id/exame.zip
          │
          ▼
  ┌──────────────────────────────────────────┐
  │              AWS Batch Job               │
  │                                          │
  │  1. Download do ZIP via S3               │
  │  2. Extração do ZIP                      │
  │  3. Descompressão JPEG-LS (gdcmconv)     │
  │  4. Conversão DICOM → NIfTI (dcm2niix)  │
  │  5. Segmentação ML (TotalSegmentator)    │
  │  6. Upload dos segmentos para S3         │
  │  7. Notificação via EventBridge          │
  └──────────────────────────────────────────┘
          │
          ▼
S3 (output)
  └── cliente_id/resultados/segmentacoes/
        ├── aorta.nii.gz
        ├── brachiocephalic_trunk.nii.gz
        └── subclavian_artery_left.nii.gz

EventBridge → dispara próxima etapa do pipeline
```

---

## 🔬 Estruturas segmentadas

| Estrutura | Relevância clínica |
|---|---|
| `aorta` | Detecção de aneurisma e ectasia aórtica |
| `brachiocephalic_trunk` | Análise vascular do arco aórtico |
| `subclavian_artery_left` | Avaliação de variações vasculares |

---

## 🛠️ Tech Stack

- **Python 3.12**
- **TotalSegmentator** — modelo de ML para segmentação de órgãos e estruturas vasculares
- **dcm2niix** — conversão de séries DICOM para volume 3D NIfTI
- **gdcmconv (GDCM)** — descompressão JPEG-LS para compatibilidade
- **AWS Batch** — execução containerizada e escalável do job
- **AWS S3** — armazenamento de input e output
- **AWS EventBridge** — notificação de conclusão para orquestração do pipeline
- **Docker** — containerização com camadas otimizadas para cache

---

## ⚙️ Variáveis de ambiente (AWS Batch)

| Variável | Descrição |
|---|---|
| `INPUT_S3_BUCKET` | Bucket S3 com o exame de entrada |
| `INPUT_S3_KEY` | Caminho do ZIP no S3 |
| `OUTPUT_S3_BUCKET` | Bucket S3 para os segmentos gerados |
| `EXAME_ID` | Identificador único do exame |
| `EXAME_TYPE` | Tipo do exame (ex: `ct_torax`) |
| `EVENT_BUS_NAME` | Nome do EventBus para notificação de conclusão |
| `ERROR_PREFIX` | Prefixo S3 para arquivos com erro (default: `erros`) |

---

## 🐳 Build e execução Docker

```bash
docker build -t totalsegmentator-pipeline .

# Simulando execução AWS Batch localmente
docker run --rm \
  -e INPUT_S3_BUCKET=meu-bucket \
  -e INPUT_S3_KEY=cliente/exame.zip \
  -e OUTPUT_S3_BUCKET=meu-bucket-output \
  -e EXAME_ID=exam_001 \
  -e EXAME_TYPE=ct_torax \
  -e EVENT_BUS_NAME=aiho-pipeline \
  totalsegmentator-pipeline
```

---

## 📤 Payload EventBridge — sucesso

```json
{
  "source": "radiolytics.segmentator",
  "detail-type": "SegmentacaoProntaParaAnalise",
  "detail": {
    "EXAME_ID": "exam_001",
    "URI_OF_SEGMENTED_FILES": "s3://bucket/cliente/resultados/segmentacoes/",
    "EXAM_TYPE": "ct_torax",
    "STATUS": "SUCCESS"
  }
}
```

Em caso de falha, o arquivo é movido automaticamente para:
```
s3://bucket/cliente_id/erros/segmentador/YYYY/MM/DD/exame_id/arquivo.zip
```

---

## 📁 Estrutura do projeto

```
TOTALSEGMENTATOR/
├── totalseglocal.py    # Script principal do pipeline
├── Dockerfile          # Imagem com Python + dcm2niix + gdcmconv + TotalSegmentator
└── requirements.txt
```

---

## 🔗 Contexto

Este pipeline é a **segunda etapa** de um sistema de detecção oportunística de doenças vasculares. Recebe exames anonimizados pelo [DICOM Anonymizer](../ANONIMIZADOR-DYCOM/) e, após a segmentação, dispara um evento EventBridge para os algoritmos de cálculo de métricas vasculares (volume, diâmetro máximo — detecção de aneurisma e ectasia de aorta).
