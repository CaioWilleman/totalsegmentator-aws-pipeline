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
    GOOD_KEYWORDS = ["ARTERIAL","SEM CONTRASTE","PRE CONTRASTE","TORAX/ABDOME", "TORAX", "THORAX", "CHEST", "ABDOMEN", "PELVIS", "MEDIASTINO", "BACIA P. MOLES", "SOFT", "PRE-CONTRASTE", "P.MOLES","ABDOME"]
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

def run_command(command_list, log_message):
    """
    Executa um comando externo (como dcm2niix ou TotalSegmentator) usando subprocess,
    captura a saída e lida com possíveis erros de forma padronizada.

    Args:
        command_list (list): Uma lista de strings representando o comando e seus argumentos.
        log_message (str): Mensagem a ser exibida no log antes de executar o comando.

    Raises:
        SystemExit: Encerra o script se o comando falhar ou não for encontrado.
    """
    logging.info(log_message)
    try:
        # Garante que as pastas de saída existam e estejam limpas antes de rodar os comandos.
        # Isso evita que `dcm2niix` misture arquivos de execuções anteriores.
        if command_list[0] == "dcm2niix":
            output_folder = command_list[command_list.index("-o") + 1] # Pega o caminho da flag -o
            if os.path.exists(output_folder): shutil.rmtree(output_folder)
            os.makedirs(output_folder, exist_ok=True)
        # Para o TotalSegmentator, apenas garantimos que a pasta exista.
        elif command_list[0] == "TotalSegmentator":
            output_folder = command_list[command_list.index("-o") + 1]
            os.makedirs(output_folder, exist_ok=True)

        # Executa o comando. `check=True` faz o Python gerar um erro se o comando falhar.
        # `capture_output=True` guarda a saída do comando em `result.stdout/stderr`.
        # `text=True` decodifica a saída como texto. `encoding="utf-8"` ajuda com caracteres especiais.
        result = subprocess.run(command_list, check=True, capture_output=True, text=True, encoding="utf-8")
        
        # Se chegou aqui, o comando foi bem-sucedido.
        logging.info(f"✅ Sucesso: {command_list[0]}")
        # Loga a saída padrão (mensagens normais) do comando, se houver.
        if result.stdout: logging.info(result.stdout)
        # Loga a saída de erro (avisos) como WARNING, se houver.
        if result.stderr: logging.warning(result.stderr)
            
    except subprocess.CalledProcessError as e:
        # O comando foi executado, mas retornou um erro (ex: dcm2niix não achou a pasta).
        logging.error(f"❌ Erro ao executar {command_list[0]} (Código de saída: {e.returncode}):")
        if e.stdout: logging.info(e.stdout) # Mostra a saída normal que ocorreu antes do erro.
        if e.stderr: logging.error(e.stderr) # Mostra a mensagem de erro específica.
        sys.exit(1) # Encerra o script.
    except FileNotFoundError:
        # O comando nem sequer foi encontrado no sistema (ex: dcm2niix não está no PATH).
        logging.error(f"❌ ERRO: Comando '{command_list[0]}' não encontrado.")
        logging.error("   Verifique se a ferramenta está instalada e se o PATH do sistema está configurado corretamente.")
        sys.exit(1)
    except Exception as e:
        # Captura qualquer outro erro inesperado durante a execução do subprocesso.
        logging.error(f"❌ Erro inesperado ao executar {command_list[0]}: {e}")
        sys.exit(1)

def main():       
    """
    Orquestra o pipeline completo:
    Descompacta ZIP -> Encontra Melhor Série -> Converte para NIfTI -> Segmenta -> Limpa.
    """
  
    # --- (1) CAMINHOS FIXOS (Como estava antes) ---
    # Define os caminhos de entrada e saída. A entrada é o ZIP anonimizado.
    zip_input_file = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\ANONIMIZADOR-FINAL\output_anonimizado\Exame_15.zip"
    nifti_output = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\TOTALSEGMENTATOR\output\img-ANON"
    segmentation_output = r"C:\Users\AIHO\Desktop\AIHO-IMAGES-FILTER\TOTALSEGMENTATOR\output\output_ANON"

    # Nome do arquivo de saída do dcm2niix
    output_name = "converted_image"

    # Define um nome para a pasta de trabalho temporária
    temp_dicom_dir = r"./temp_dicom_work"

   # Garante que a pasta temporária esteja limpa antes de começar.
    if os.path.exists(temp_dicom_dir):
        shutil.rmtree(temp_dicom_dir)

    # --- ETAPA 0: Descompactar o ZIP ---
    logging.info(f"🔄 Descompactando '{zip_input_file}' para '{temp_dicom_dir}'...")

    try:
        # Abre o arquivo ZIP em modo de leitura ('r').
        with zipfile.ZipFile(zip_input_file, 'r') as zip_ref:
            # Extrai todo o conteúdo para a pasta temporária.
            zip_ref.extractall(temp_dicom_dir)
        logging.info("✅ Descompactação concluída!")
    except Exception as e:
        logging.error(f"❌ Falha ao descompactar o arquivo ZIP: {e}")
        sys.exit(1)

    # --- ETAPA 1: Encontrar a Série Principal ---
    # Chama nossa função inteligente para analisar as pastas e retornar o caminho da melhor.
    best_series_folder = find_best_series(temp_dicom_dir)
    if best_series_folder is None:
        sys.exit(1) #

    # --- ETAPA 2: Converter DICOM -> NIfTI ---
    # Monta a lista de argumentos para o comando dcm2niix.
    dcm2niix_cmd = [
        "dcm2niix",
        "-z", "y",
        "-o",nifti_output,
        "-f",output_name,
        best_series_folder

    ]
    
    # Chama nossa função helper para executar o comando de forma segura.
    run_command(dcm2niix_cmd, "🔄 Convertendo DICOM para NIfTI usando dcm2niix...")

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

    # --- ETAPA 3: Rodar o TotalSegmentator ---
    # Monta o caminho completo para o arquivo NIfTI que o dcm2niix acabou de criar.
    nifti_file = os.path.join(nifti_output, output_name + ".nii.gz")
    # Verifica se o arquivo NIfTI realmente foi criado.
    if not os.path.exists(nifti_file):
        logging.error(f"❌ Arquivo NIfTI não encontrado em: {nifti_file}. Verifique o output do dcm2niix.")
        sys.exit(1)

    logging.info(f"✅ Arquivo NIfTI pronto para segmentação: {nifti_file}")


    logging.info("Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")


    os.makedirs(segmentation_output, exist_ok=True)

    # Define a lista de ROIs (Regiões de Interesse) que queremos segmentar.
    # Isso economiza tempo e memória. Adapte conforme sua necessidade.
    rois_de_interesse = [
        "aorta", 
        "brachiocephalic_trunk", 
        "subclavian_artery_left"
    ]

    # Monta a lista de argumentos para o comando TotalSegmentator.
    totalseg_cmd = ["TotalSegmentator", 
                    "-i", nifti_file,
                    "-o", segmentation_output,
                    "--roi_subset"] + rois_de_interesse

    # Chama nossa função helper para executar o comando de forma segura.
    run_command(totalseg_cmd, "🚀 Rodando TotalSegmentator... isso pode levar alguns minutos ⏳")

    try:
        subprocess.run(totalseg_cmd, check=True)
        logging.info("✅ Segmentação concluída com sucesso!")
    except subprocess.CalledProcessError as e:
        logging.info(f"❌ Erro ao rodar o TotalSegmentator: {e}")

    # --- Ponto de Entrada do Script ---
    # Garante que a função `main()` só será executada quando rodamos este arquivo diretamente.
    logging.info(f"🧹 Limpando pasta de trabalho temporária: '{temp_dicom_dir}'")
    if os.path.exists(temp_dicom_dir):
        shutil.rmtree(temp_dicom_dir)

logging.info("🎉 Pipeline concluído!")

# --- Ponto de Entrada do Script ---
# Garante que a função `main()` só será executada quando rodamos este arquivo diretamente.
if __name__ == "__main__":
    main()

