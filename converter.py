from datetime import datetime
import nibabel as nib
import os
import subprocess
import sys
import logging
import shutil
import zipfile
import pydicom

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = f"segmentador_{timestamp}.log"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(f"./log/{log_filename}", mode="w", encoding="utf-8"),
        logging.StreamHandler(),  # Isso mantém a saída no terminal também
    ],
)


def find_best_series(temp_dir):
    """
    Analisa a pasta temporária descompactada, lê os metadados DICOM e seleciona
    a série mais provável de ser a aquisição principal para segmentação,
    baseado em palavras-chave e número de arquivos.
    """
    logging.info(f"🔎 Analisando séries dentro de '{temp_dir}' para seleção inteligente...")
    
    candidate_series = [] # Lista para guardar as informações das séries encontradas

    # `os.walk` encontra todas as subpastas que contêm arquivos .dcm
    for root, dirs, files in os.walk(temp_dir):
        dcm_files = [f for f in files if f.lower().endswith('.dcm')]
        if not dcm_files:
            continue # Pula pastas que não têm arquivos .dcm

        file_count = len(dcm_files)
        logging.info(f"  Encontrada pasta de série: '{os.path.basename(root)}' (contém {file_count} arquivos .dcm)")

        # Lê os metadados do PRIMEIRO arquivo DICOM da pasta para análise
        first_dcm_path = os.path.join(root, dcm_files[0])
        try:
            # `stop_before_pixels=True` acelera a leitura, pois só queremos o cabeçalho
            ds = pydicom.dcmread(first_dcm_path, stop_before_pixels=True)
            
            series_description = ds.get("SeriesDescription", "").upper() # Pega a descrição em maiúsculas
            image_type = ds.get("ImageType", []) # Pega o tipo de imagem (pode ter múltiplos valores)
            
            # Guarda as informações desta série candidata
            candidate_series.append({
                "path": root,
                "file_count": file_count,
                "description": series_description,
                "image_type": image_type
            })
            
        except Exception as e:
            logging.warning(f"  Não foi possível ler metadados de {first_dcm_path}: {e}")
            continue

    if not candidate_series:
        logging.error("❌ Nenhuma pasta com arquivos .dcm válidos foi encontrada no ZIP.")
        sys.exit(1)

    # --- LÓGICA DE PONTUAÇÃO ---
    best_series = None
    highest_score = -float('inf') # Começa com a menor pontuação possível

    # Palavras-chave de prioridade (pontuação positiva)
    GOOD_KEYWORDS = ["AXIAL", "HELICAL", "TORAX", "THORAX", "CHEST", "ABDOMEN", "PELVIS", "MEDIASTINO", "P.MOLES", "SOFT"]
    # Palavras-chave de exclusão (pontuação negativa muito alta)
    BAD_KEYWORDS = ["SCOUT", "LOCALIZER", "TOPOGRAM", "CALIBRATION", "P.OSSEA", "BONE", "DOSE", "SECONDARY", "MPR", "MIP", "RECON", "DERIVED"]

    logging.info("  Calculando pontuação para cada série candidata...")
    for series in candidate_series:
        score = 0
        desc = series["description"]
        img_type = series["image_type"]
        
        # Bônus por palavras-chave boas na descrição
        for keyword in GOOD_KEYWORDS:
            if keyword in desc:
                score += 10
                
        # Penalidade ENORME por palavras-chave ruins
        for keyword in BAD_KEYWORDS:
            if keyword in desc:
                score -= 1000 # Praticamente elimina a série

        # Bônus por ser imagem Original/Primária e Axial (informações do ImageType)
        if "ORIGINAL" in img_type and "PRIMARY" in img_type:
            score += 5
        if "AXIAL" in img_type:
            score += 15 # Prioridade alta para axial

        # Bônus por ter muitas imagens (funciona como desempate)
        score += series["file_count"] / 100.0 # Um pequeno bônus por número de arquivos
        
        logging.info(f"    - Série '{os.path.basename(series['path'])}' (Desc: '{desc}') - Pontuação: {score:.2f}")

        # Atualiza a melhor série encontrada se a pontuação atual for maior
        if score > highest_score:
            highest_score = score
            best_series = series

    if not best_series:
        logging.error("❌ Não foi possível determinar a melhor série para processamento.")
        sys.exit(1)

    logging.info(f"🏆 Série principal selecionada (Score: {highest_score:.2f}): '{best_series['path']}'")
    return best_series['path'] # Retorna o caminho da pasta da melhor série

# ===============================
# CONFIGURAÇÕES PRINCIPAIS
# ===============================
# Caminhos (ajuste pro seu caso)
zip_input_file = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\ANONIMIZADOR-FINAL\output_anonimizado\Exame_06.zip"
# zip_input_file = r"./input/DICOM-5480025"
nifti_output = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\TOTALSEGMENTATOR\output\img-ANON"
segmentation_output = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\TOTALSEGMENTATOR\output\output_ANON"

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


best_series_folder = find_best_series(temp_dicom_dir)



logging.info("🔄 Convertendo DICOM para NIfTI usando dcm2niix...")


dcm2niix_cmd = [
    "dcm2niix",
    "-z", "y",
    "-o",nifti_output,
    "-f",output_name,
    best_series_folder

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



nifti_file = os.path.join(nifti_output, output_name + ".nii.gz")

if not os.path.exists(nifti_file):
    logging.error(f"❌ Arquivo NIfTI não encontrado em: {nifti_file}. Verifique o output do dcm2niix.")
    sys.exit(1)

logging.info(f"✅ Arquivo NIfTI pronto para segmentação: {nifti_file}")


logging.info("Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")


os.makedirs(segmentation_output, exist_ok=True)

rois_de_interesse = [
    "aorta", 
    "brachiocephalic_trunk", 
    "subclavian_artery_left"
]

totalseg_cmd = ["TotalSegmentator", 
                "-i", nifti_file,
                "-o", segmentation_output,
                "--roi_subset"] + rois_de_interesse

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
