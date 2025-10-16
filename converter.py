from datetime import datetime
import nibabel as nib
import os
import subprocess
import sys
import logging
import shutil
import zipfile

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = f"segmentador_{timestamp}.log"

# --- Configuração do Logging ---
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
zip_input_file = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\ANONIMIZADOR-FINAL\output_anonimizado\Exame_17.zip"
# zip_input_file = r"./input/DICOM-5480025"
nifti_output = r"./output/img-ANON"
segmentation_output = r"./output/output_ANON"

# Nome do arquivo de saída do dcm2niix
output_name = "converted_image"

# ===============================
# 0️⃣ - Descompactar o ZIP de Entrada
# ===============================

# Define um nome para a pasta de trabalho temporária
temp_dicom_dir = r"./temp_dicom_work"

# Limpa qualquer pasta temporária de execuções anteriores
if os.path.exists(temp_dicom_dir):
    shutil.rmtree(temp_dicom_dir)

logging.info(f"🔄 Descompactando '{zip_input_file}' para '{temp_dicom_dir}'...")

try:
    with zipfile.ZipFile(zip_input_file, 'r') as zip_ref:
        zip_ref.extractall(temp_dicom_dir)
    logging.info("✅ Descompactação concluída!")
except Exception as e:
    logging.error(f"❌ Falha ao descompactar o arquivo ZIP: {e}")
    sys.exit(1)

# ===============================
# 1️⃣ - Encontrar a Série Principal (Sua lógica!)
# ===============================

logging.info(f"🔎 Analisando séries dentro de '{temp_dicom_dir}'...")

best_series_folder = None
max_file_count = 0

# `os.walk` vai nos ajudar a encontrar as subpastas (Exame_01/Serie-01, etc.)
for root, dirs, files in os.walk(temp_dicom_dir):
    # A pasta que queremos é a que contém os arquivos .dcm
    if any(f.lower().endswith('.dcm') for f in files):
        file_count = len([f for f in files if f.lower().endswith('.dcm')])
        logging.info(f"  Encontrada pasta de série: '{root}' (contém {file_count} arquivos .dcm)")

        # Verifica se esta série é a maior que encontramos até agora
        if file_count > max_file_count:
            max_file_count = file_count
            best_series_folder = root

if not best_series_folder:
    logging.error("❌ Nenhuma pasta com arquivos .dcm foi encontrada no ZIP.")
    sys.exit(1)

logging.info(f"🏆 Série principal selecionada: '{best_series_folder}' (com {max_file_count} arquivos)")


# ===============================
# 2️⃣ - Converter DICOM -> NIfTI com dcm2niix
# ===============================

logging.info("🔄 Convertendo DICOM para NIfTI usando dcm2niix...")

# Comando do dcm2niix
dcm2niix_cmd = [
    "dcm2niix",
    "-z", "y",
    "-o",nifti_output,
    "-f",output_name,
    best_series_folder,
]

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
# 3️⃣ - Rodar o TotalSegmentator no NIfTI convertido
# ===============================

nifti_file = os.path.join(nifti_output, output_name + ".nii.gz")

if not os.path.exists(nifti_file):
    logging.error(f"❌ Arquivo NIfTI não encontrado em: {nifti_file}. Verifique o output do dcm2niix.")
    sys.exit(1)

logging.info(f"✅ Arquivo NIfTI pronto para segmentação: {nifti_file}")



logging.info("Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")

# Garante que a pasta de saída da segmentação exista
os.makedirs(segmentation_output, exist_ok=True)

totalseg_cmd = ["TotalSegmentator", 
                "-i", nifti_file,
                "-o", segmentation_output,
                "--fast"]

try:
    subprocess.run(totalseg_cmd, check=True)
    logging.info("✅ Segmentação concluída com sucesso!")
except subprocess.CalledProcessError as e:
    logging.info(f"❌ Erro ao rodar o TotalSegmentator: {e}")

# ===============================
# 4️⃣ - Limpeza Final
# ===============================
logging.info(f"🧹 Limpando pasta de trabalho temporária: '{temp_dicom_dir}'")
if os.path.exists(temp_dicom_dir):
    shutil.rmtree(temp_dicom_dir)

logging.info("🎉 Pipeline concluído!")
