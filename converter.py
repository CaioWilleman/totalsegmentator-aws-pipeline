from datetime import datetime
import nibabel as nib
import os
import subprocess
import sys
import logging
import shutil

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = f"segmentador_{timestamp}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(log_filename, mode="w", encoding="utf-8"),
        logging.StreamHandler(),  # Isso mantém a saída no terminal também
    ],
)

# ===============================
# CONFIGURAÇÕES PRINCIPAIS
# ===============================
# Caminhos (ajuste pro seu caso)
dicom_input = r"./input/DICOM-9986410"
# dicom_input = r"./input/DICOM-5480025"
nifti_output = r"./output/img-ANON"
segmentation_output = r"./output/output_ANON"

# Nome do arquivo de saída do dcm2niix
output_name = "converted_image"

# renomear o arquivo de entrada DICOM se necessário

for nome_arquivo in os.listdir(dicom_input):
    # Verifica se o nome começa com 'ANON_' e termina com '.dcm'
    if nome_arquivo.startswith("ANON_") and nome_arquivo.endswith(".dcm"):
        # Remove o prefixo
        novo_nome = nome_arquivo.replace("ANON_", "", 1)

        # Caminhos completos
        caminho_antigo = os.path.join(dicom_input, nome_arquivo)
        caminho_novo = os.path.join(dicom_input, novo_nome)

        # Renomeia o arquivo
        os.rename(caminho_antigo, caminho_novo)
        print(f"Renomeado: {nome_arquivo} -> {novo_nome}")

# ===============================
# 1️⃣ - Converter DICOM -> NIfTI com dcm2niix
# ===============================

logging.info("🔄 Convertendo DICOM para NIfTI usando dcm2niix...")

# Comando do dcm2niix
dcm2niix_cmd = [
    "dcm2niix",
    "-z",
    "y",
    "-o",
    nifti_output,
    "-f",
    "%p_%s_%z",  # Usa protocolo, série e sequência para nomear
    dicom_input,
]


import subprocess

try:

    if os.path.exists(nifti_output):
        shutil.rmtree(nifti_output)
    os.makedirs(nifti_output, exist_ok=True)

    result = subprocess.run(dcm2niix_cmd, check=True, capture_output=True, text=True)
    logging.info("✅ Conversão concluída com sucesso!")
    if result.stdout:
        logging.info(result.stdout)
    if result.stderr:
        logging.warning(result.stderr)

except subprocess.CalledProcessError as e:
    logging.error(f"❌ Erro ao converter com dcm2niix: {e}")
    if e.stdout:
        logging.info(e.stdout)
    if e.stderr:
        logging.error(e.stderr)
    sys.exit(1)

# ===============================
# 2️⃣ - Rodar o TotalSegmentator no NIfTI convertido
# ===============================

pasta_nifti = "./output/img-ANON"
maior_shape = 0
melhor_arquivo = None

for arquivo in os.listdir(pasta_nifti):
    if arquivo.endswith(".nii.gz"):
        caminho = os.path.join(pasta_nifti, arquivo)
        try:
            img = nib.load(caminho)
            shape = img.shape
            if shape[2] > maior_shape:
                maior_shape = shape[2]
                melhor_arquivo = caminho
        except Exception as e:
            logging.info(f"Erro ao ler {arquivo}: {e}")
            logging.info(e)

logging.info(f"✅ Melhor candidato para segmentação: {melhor_arquivo}")

# Caminho completo do arquivo NIfTI convertido
# nifti_file = os.path.join(nifti_output, output_name + ".nii.gz")

# Garante que o arquivo realmente existe
if not os.path.exists(caminho):
    logging.info(f"❌ Arquivo NIfTI não encontrado em: {caminho}")
    sys.exit(1)

logging.info("Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")

# Garante que a pasta de saída da segmentação exista
os.makedirs(segmentation_output, exist_ok=True)

totalseg_cmd = ["TotalSegmentator", "-i", caminho, "-o", segmentation_output]

try:
    subprocess.run(totalseg_cmd, check=True)
    logging.info("✅ Segmentação concluída com sucesso!")
except subprocess.CalledProcessError as e:
    logging.info(f"❌ Erro ao rodar o TotalSegmentator: {e}")
