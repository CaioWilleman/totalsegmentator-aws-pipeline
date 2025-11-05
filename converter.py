from datetime import datetime
import nibabel as nib
import os
import subprocess
import sys
import logging
import shutil
import zipfile
import pydicom
import boto3
import json
import time

s3_client = boto3.client('s3', region_name="us-east-1")
eb_client = boto3.client('events', region_name="us-east-1")

timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_filename = f"segmentador_{timestamp}.log"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    # handlers=[
    #     logging.FileHandler(f"./log/{log_filename}", mode="w", encoding="utf-8"),
    #     logging.StreamHandler(),  # Isso mantém a saída no terminal também
    # ],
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
    BAD_KEYWORDS = ["COR","SCOUT","SAG", "LOCALIZER", "TOPOGRAM", "CALIBRATION", "P.OSSEA", "BONE", "DOSE", "SECONDARY", "MPR", "MIP", "RECON", "DERIVED"]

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

 # ===============================
# FUNÇÃO PRINCIPAL (MAIN) - VERSÃO DE NUVEM
# ===============================
def main():
    """
    Orquestra o pipeline completo (rodando dentro do AWS Batch):
    1. Lê os caminhos de S3 das Variáveis de Ambiente.
    2. Baixa o ZIP anonimizado do S3.
    3. Descompacta e Encontra a Melhor Série.
    4. Converte para NIfTI (dcm2niix).
    5. Segmenta (TotalSegmentator).
    6. Faz o upload das máscaras de segmentação para o S3.
    7. Limpa tudo.
    """
    logging.info("--- INICIANDO JOB DE SEGMENTAÇÃO NO AWS BATCH ---")

    # --- 1. LER O "ENVELOPE" (Variáveis de Ambiente) ---
    try:
        # A Lambda 2 (Anonimizador) que vai "preencher" isso para nós
        input_bucket = os.environ['INPUT_S3_BUCKET']
        input_key = os.environ['INPUT_S3_KEY']
        output_bucket = os.environ['OUTPUT_S3_BUCKET']
        exame_type = os.environ['EXAME_TYPE']
        event_bus_name = os.environ['EVENT_BUS_NAME']
        exame_id = os.environ['EXAME_ID']
       
    except KeyError as e:
        logging.error(f"❌ ERRO CRÍTICO: Variável de ambiente não definida: {e}! O Job não pode continuar.")
        logging.error(" Verifique a configuração do 'Transformador de Entrada' no EventBridge.")
        sys.exit(1)

    # --- GERAR O CAMINHO DE SAÍDA DINÂMICO ---
    # Pega o diretório do arquivo ZIP de entrada
    # Ex: "pasta/hash123"
    input_directory = os.path.dirname(input_key)

        # Cria o prefixo de saída dentro desse mesmo diretório
    # Ex: "pasta/hash123/resultados/segmentacoes"
    output_prefix = os.path.join(input_directory, "resultados", "segmentacoes")

    logging.info(f"Caminho de saída dinâmico definido para: s3://{output_bucket}/{output_prefix}/")

    # --- 2. DEFINIR CAMINHOS DE TRABALHO TEMPORÁRIOS ---
    # (Dentro do contêiner Docker, tudo acontece na pasta /tmp/)
    zip_filename = os.path.basename(input_key)
    temp_zip_path = f"/tmp/{zip_filename}"
    temp_dicom_dir = "/tmp/dicom_work"
    temp_nifti_dir = "/tmp/nifti_output"
    temp_segmentation_dir = "/tmp/segmentation_output"
    output_nifti_name = "converted_image"

    nifti_file_path = os.path.join(temp_nifti_dir, output_nifti_name + ".nii.gz")

    # Garante que as pastas temporárias estejam limpas
    if os.path.exists(temp_dicom_dir): shutil.rmtree(temp_dicom_dir)
    if os.path.exists(temp_nifti_dir): shutil.rmtree(temp_nifti_dir)
    if os.path.exists(temp_segmentation_dir): shutil.rmtree(temp_segmentation_dir)
    os.makedirs(temp_dicom_dir, exist_ok=True)
    
    try:
        # --- ETAPA 0: Baixar o ZIP do S3 ---
        logging.info(f"🔄 Baixando '{input_key}' do balde '{input_bucket}'...")
        s3_client.download_file(input_bucket, input_key, temp_zip_path)
        
        # --- ETAPA 1: Descompactar ---
        logging.info(f"🔄 Descompactando para '{temp_dicom_dir}'...")
        with zipfile.ZipFile(temp_zip_path, 'r') as zip_ref:
            zip_ref.extractall(temp_dicom_dir)
        logging.info("✅ Descompactação concluída!")

        # --- ETAPA 2: Encontrar a Série Principal ---
        best_series_folder = find_best_series(temp_dicom_dir)
        if best_series_folder is None: sys.exit(1)

        # --- ETAPA 3: Converter DICOM -> NIfTI ---
        dcm2niix_cmd = [
            "dcm2niix", "-z", "y",
            "-o", temp_nifti_dir,
            "-f", output_nifti_name,
            best_series_folder
        ]
        run_command(dcm2niix_cmd, "🔄 Convertendo DICOM para NIfTI (dcm2niix)...")

        # --- ETAPA 4: Rodar o TotalSegmentator ---
        nifti_file_path = os.path.join(temp_nifti_dir, output_nifti_name + ".nii.gz")
        if not os.path.exists(nifti_file_path):
            raise Exception(f"Arquivo NIfTI não encontrado em: {nifti_file_path}")
        
        rois_de_interesse = [
            "aorta", "brachiocephalic_trunk", "subclavian_artery_left"
        ]
        totalseg_cmd = [
            "TotalSegmentator", 
            "-i", nifti_file_path,
            "-o", temp_segmentation_dir, # Salva na pasta temporária
            "--fast",
            "--roi_subset"
        ] + rois_de_interesse
        run_command(totalseg_cmd, "🚀 Rodando TotalSegmentator...")

        # --- ETAPA 5: Upload dos Resultados (As Máscaras) ---
        logging.info(f"📤 Fazendo upload das segmentações para s3://{output_bucket}/{output_prefix}/")
        
        
        files_uploaded_count = 0
        for filename in os.listdir(temp_segmentation_dir):
            if filename.endswith(".nii.gz"):
                local_file_path = os.path.join(temp_segmentation_dir, filename)
                output_s3_key = os.path.join(output_prefix, filename)
                
                s3_client.upload_file(local_file_path, output_bucket, output_s3_key)
                logging.info(f"  -> Upload de '{filename}' concluído.")
                files_uploaded_count += 1
        
        if files_uploaded_count == 0:
            logging.warning("⚠️ Nenhum arquivo  foi encontrado.")

        # --- FIM DO LOOP ---

        # --- ETAPA 5.5: Disparar Evento (Refatorado - Envia a PASTA) ---
        logging.info("📤 Disparando evento 'SegmentacaoProntaParaAnalise'...")
        
     
        uri_da_pasta_de_segmentacao = f"s3://{output_bucket}/{output_prefix}/"

        
        next_payload = {
            "EXAME_ID": exame_id,
            "URI_OF_SEGMENTED_FILES": uri_da_pasta_de_segmentacao,
            "EXAM_TYPE": exame_type
        }
        
        eb_client.put_events(
            Entries=[{
                "EventBusName": event_bus_name,
                "Source": "radiolytics.segmentator",
                "DetailType": "SegmentacaoProntaParaAnalise",
                "Detail": json.dumps(next_payload)
            }]
        )
        logging.info("✅ Evento enviado para o Analisador.")

    except Exception as e:
        logging.error(f"❌ Falha GERAL no processamento do Job. Erro: {e}", exc_info=True)
        sys.exit(1) # Faz o Job do Batch falhar
    
    finally:
        # --- ETAPA 6: Limpeza Final ---
        logging.info(f"🧹 Limpando pastas de trabalho temporárias...")
        if os.path.exists(temp_dicom_dir): shutil.rmtree(temp_dicom_dir)
        if os.path.exists(temp_nifti_dir): shutil.rmtree(temp_nifti_dir)
        if os.path.exists(temp_segmentation_dir): shutil.rmtree(temp_segmentation_dir)
        if os.path.exists(temp_zip_path): os.remove(temp_zip_path)

    logging.info("🎉 Pipeline de segmentação concluído com sucesso!")

# --- Ponto de Entrada do Script ---
if __name__ == "__main__":
    main()
   