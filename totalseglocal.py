import os
import shutil
import zipfile
import subprocess
import boto3
import logging
import sys
import json
from datetime import datetime

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)


AWS_REGION = "us-east-1"


try:
    s3_client = boto3.client("s3", region_name=AWS_REGION)
    eb_client = boto3.client("events", region_name=AWS_REGION)
except:
    s3_client = None
    eb_client = None

ROIS = ["aorta", "brachiocephalic_trunk", "subclavian_artery_left"]

def run_command(command, description):
    logging.info(f"🚀 Executando: {description}")
    try:
        subprocess.run(command, check=True)
        logging.info("✅ Sucesso.")
    except subprocess.CalledProcessError as e:
        logging.error(f"❌ Erro ao executar {command[0]}: {e}")
        raise e

def handle_processing_failure(input_bucket, input_key, error_prefix, exame_id, error_message):
    logging.error(f"❌ FALHA CRÍTICA: {error_message}", exc_info=True)
    
    if not s3_client:
        logging.error("Clientes AWS não disponíveis. Abortando.")
        sys.exit(1)

    try:
        if not input_bucket or not input_key:
            sys.exit(1)
        
        
        
        try: cliente_id = input_key.split("/")[0]
        except: cliente_id = "unknown"

        zip_filename = os.path.basename(input_key)
        hoje = datetime.now()
        path_data = [hoje.strftime("%Y"), hoje.strftime("%m"), hoje.strftime("%d")]
        
        
        e_id = str(exame_id) if exame_id else "unknown_exam"

        error_key = os.path.join(
            cliente_id,
            error_prefix if error_prefix else "erros",
            "segmentador",
            *path_data,
            e_id,
            zip_filename
        ).replace("\\", "/")
        
        logging.warning(f"🚚 Movendo arquivo falho para: {error_key}")
        
        s3_client.copy_object(
            Bucket=input_bucket, 
            CopySource={"Bucket": input_bucket, "Key": input_key}, 
            Key=error_key
        )
        s3_client.delete_object(Bucket=input_bucket, Key=input_key)
        logging.info("✅ Arquivo movido para pasta de erro.")

    except Exception as e:
        logging.error(f"🚨 Falha ao mover arquivo de erro: {e}")

    sys.exit(1)

def main():
    
    input_bucket = os.environ.get("INPUT_S3_BUCKET")
    input_key = os.environ.get("INPUT_S3_KEY")
    output_bucket = os.environ.get("OUTPUT_S3_BUCKET")
    
    exame_id = os.environ.get("EXAME_ID")
    exame_type = os.environ.get("EXAME_TYPE")
    event_bus_name = os.environ.get("EVENT_BUS_NAME")
    error_prefix = os.environ.get("ERROR_PREFIX", "erros")

    
    base_tmp = "/tmp"
    zip_path = os.path.join(base_tmp, "input.zip")
    extracted_path = os.path.join(base_tmp, "dicom_raw")
    decompressed_path = os.path.join(base_tmp, "dicom_decompressed")
    converted_path = os.path.join(base_tmp, "converted_nifti")
    segmentation_output_path = os.path.join(base_tmp, "segmentation_output")

    
    for p in [extracted_path, decompressed_path, converted_path, segmentation_output_path]:
        if os.path.exists(p): shutil.rmtree(p)

    try:
       
        if input_bucket and input_key and s3_client:
            logging.info(f"⬇️ Baixando {input_key}...")
            s3_client.download_file(input_bucket, input_key, zip_path)
        
        if not os.path.exists(zip_path):
            raise Exception("Arquivo de entrada não encontrado.")

        logging.info(f"🔍 Extraindo ZIP...")
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extractall(extracted_path)

        
        logging.info("🔄 Descomprimindo JPEG-LS...")
        os.makedirs(decompressed_path, exist_ok=True)
        dicom_found = False
        for root, _, files in os.walk(extracted_path):
            for file in files:
                if file.lower().endswith(".dcm") or "." not in file:
                    src = os.path.join(root, file)
                    dst = os.path.join(decompressed_path, file)
                    try:
                        subprocess.run(["gdcmconv", "--raw", "-i", src, "-o", dst], check=False, capture_output=True)
                        if os.path.exists(dst): dicom_found = True
                    except: pass
        
        if not dicom_found: raise Exception("Nenhum DICOM válido extraído.")

       
        logging.info("🔄 Convertendo NIfTI...")
        os.makedirs(converted_path, exist_ok=True)
        run_command(["dcm2niix", "-z", "y", "-f", "image", "-o", converted_path, decompressed_path], "dcm2niix")

        
        logging.info("🔄 Iniciando Segmentação...")
        os.makedirs(segmentation_output_path, exist_ok=True)
        
        nifti_files = [f for f in os.listdir(converted_path) if f.endswith(".nii.gz") or f.endswith(".nii")]
        if not nifti_files: raise Exception("Nenhum NIfTI gerado.")

        
        input_directory = os.path.dirname(input_key) if input_key else "manual"
        
        s3_output_root = os.path.join(input_directory, "resultados", "segmentacoes").replace("\\", "/")

        uploaded_files_count = 0

        for arquivo in nifti_files:
            input_nii = os.path.join(converted_path, arquivo)
            
            
            clean_name = os.path.splitext(arquivo)[0].replace(".nii", "")
            current_output_dir = os.path.join(segmentation_output_path, f"segmentado_{clean_name}")
            os.makedirs(current_output_dir, exist_ok=True)

            logging.info(f"🧠 Processando: {arquivo} com ROIs: {ROIS}")

            subprocess.run(
                [
                    "TotalSegmentator",
                    "-i",
                    input_nii,
                    "-o",
                    current_output_dir,
                    "--roi_subset",
                ]
                + ROIS
                + ["--nr_thr_saving", "1", "--verbose"],
                check=True,
            )

            
            for f in os.listdir(current_output_dir):
                if f.endswith(".nii.gz"):
                    local_file = os.path.join(current_output_dir, f)
                    
                    
                    s3_key = os.path.join(s3_output_root, f"segmentado_{clean_name}", f).replace("\\", "/")
                    
                    if output_bucket and s3_client:
                        logging.info(f"Enviando {f} -> {s3_key}")
                        s3_client.upload_file(local_file, output_bucket, s3_key)
                        uploaded_files_count += 1

       
        if event_bus_name and output_bucket and uploaded_files_count > 0 and eb_client:
            
            final_s3_path = f"s3://{output_bucket}/{s3_output_root}/"
            
            payload = {
                "EXAME_ID": exame_id,
                "URI_OF_SEGMENTED_FILES": final_s3_path,
                "EXAM_TYPE": exame_type,
                "STATUS": "SUCCESS"
            }
            logging.info("📨 Disparando EventBridge...")
            eb_client.put_events(Entries=[{
                "EventBusName": event_bus_name,
                "Source": "radiolytics.segmentator",
                "DetailType": "SegmentacaoProntaParaAnalise",
                "Detail": json.dumps(payload)
            }])

        logging.info("🎉 Processo finalizado com sucesso!")

    except Exception as e:
        if s3_client:
            handle_processing_failure(input_bucket, input_key, error_prefix, exame_id, str(e))
        else:
            logging.error(f"❌ Erro Crítico Local: {e}")
            sys.exit(1)

if __name__ == "__main__":
    main()