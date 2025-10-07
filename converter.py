import os
import subprocess
import sys
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ===============================
# CONFIGURAÇÕES PRINCIPAIS
# ===============================

# Caminhos (ajuste pro seu caso)
dicom_input = r"./input/DICOM-9986410"
nifti_output = r"./output/img-9986410"
segmentation_output = r"./output/output_segments"

# Nome do arquivo de saída do dcm2niix
output_name = "converted_image"

# ===============================
# 1️⃣ - Converter DICOM -> NIfTI com dcm2niix
# ===============================

logging.info("🔄 Convertendo DICOM para NIfTI usando dcm2niix...")

# Garante que a pasta de saída exista
os.makedirs(nifti_output, exist_ok=True)

# Comando do dcm2niix
dcm2niix_cmd = [
    "dcm2niix",
    "-z",
    "y",  # comprimir em .nii.gz
    "-o",
    nifti_output,
    "-f",
    output_name,
    dicom_input,
]

try:
    subprocess.run(dcm2niix_cmd, check=True)
    logging.info("✅ Conversão concluída com sucesso!")
except subprocess.CalledProcessError as e:
    logging.info("❌ Erro ao converter com dcm2niix:", e)
    sys.exit(1)

# ===============================
# 2️⃣ - Rodar o TotalSegmentator no NIfTI convertido
# ===============================

# Caminho completo do arquivo NIfTI convertido
nifti_file = os.path.join(nifti_output, output_name + ".nii.gz")

# Garante que o arquivo realmente existe
if not os.path.exists(nifti_file):
    logging.info(f"❌ Arquivo NIfTI não encontrado em: {nifti_file}")
    sys.exit(1)

logging.info("Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")

# Garante que a pasta de saída da segmentação exista
os.makedirs(segmentation_output, exist_ok=True)

totalseg_cmd = ["TotalSegmentator", "-i", nifti_file, "-o", segmentation_output]

try:
    subprocess.run(totalseg_cmd, check=True)
    logging.info("✅ Segmentação concluída com sucesso!")
except subprocess.CalledProcessError as e:
    logging.info("❌ Erro ao rodar o TotalSegmentator:", e)
