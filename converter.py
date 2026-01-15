"""
Script de Segmentação do Pipeline de Imagens - AWS Batch

Este script é o "cérebro" do job de segmentação que roda no AWS Batch.
Sua função é:
1. Baixar um ZIP de exames DICOM anonimizados do S3.
2. Descompactar o ZIP.
3. Encontrar a(s) série(s) de imagens mais relevante(s) para segmentação.
4. Lidar com casos de "empate" (ex: múltiplas séries 'VOLUME STD' para o mesmo exame).
5. Descompactar imagens (ex: JPEG-LS) usando 'gdcmconv'.
6. Converter a(s) série(s) de DICOM para NIfTI (formato .nii.gz) usando 'dcm2niix'.
7. Decidir quais ROIs (vasos) segmentar com base no Protocol Name (ex: 1 para Lombar, 3 para Torácica).
8. Rodar o 'TotalSegmentator' para extrair as máscaras desses ROIs.
9. Salvar as máscaras NIfTI no S3, organizadas em pastas pelo Protocol Name.
10. Disparar um evento no EventBridge para o próximo passo do pipeline (Analisador).
"""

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
import nibabel.processing

s3_client = boto3.client("s3", region_name="us-east-1")
eb_client = boto3.client("events", region_name="us-east-1")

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


def handle_processing_failure(
    input_bucket, input_key, error_prefix, exame_id, error_message
):
    """
    Trata uma falha no processamento, movendo o arquivo de 'output/'
    para 'error/segmentador/' e, em seguida, falha o job do Batch.
    """
    logging.error(f"❌ FALHA CRÍTICA NO PROCESSAMENTO: {error_message}", exc_info=True)
    try:

        zip_filename = os.path.basename(input_key)
        hoje = datetime.now()
        ano = hoje.strftime("%Y")
        mes = hoje.strftime("%m")
        dia = hoje.strftime("%d")

        try:
            cliente_id = input_key.split("/")[0]
        except Exception:
            cliente_id = "Cliente Desconhecido"

        error_key = os.path.join(
            cliente_id,
            error_prefix,
            "segmentador",
            ano,
            mes,
            dia,
            exame_id,
            zip_filename,
        )

        logging.warning(
            f"🚚 Movendo arquivo com falha '{input_key}' para 's3://{input_bucket}/{error_key}'"
        )
        copy_source = {"Bucket": input_bucket, "Key": input_key}
        s3_client.copy_object(
            Bucket=input_bucket, CopySource=copy_source, Key=error_key
        )

        s3_client.delete_object(Bucket=input_bucket, Key=input_key)
        logging.info("✅ Arquivo com falha movido para 'error' com sucesso.")

    except Exception as s3_error:
        logging.error(
            f"🚨 CRÍTICO: FALHA AO MOVER O ARQUIVO para 'error'. Erro: {s3_error}",
            exc_info=True,
        )
        logging.error(f"O arquivo {input_key} pode estar preso na pasta 'output'.")

    sys.exit(1)


def find_relevant_series_list(temp_dir):
    """
    Identifica as séries DICOM mais relevantes para segmentação em um diretório.

    A função varre recursivamente `temp_dir`, lendo metadados (como
    `SeriesDescription`, `ImageType` e `ProtocolName`) do primeiro arquivo .dcm
    de cada subpasta.

    Ela aplica um sistema de pontuação para classificar cada série,
    priorizando imagens Axiais, Originais, e com palavras-chave relevantes
    (ex: "TORAX", "ARTERIAL") enquanto penaliza fortemente imagens indesejadas
    (ex: "SCOUT", "LOCALIZER", "BONE").

    A principal característica é que ela não retorna apenas o *vencedor* com
    a maior pontuação, mas todas as séries que atingem um *score* próximo
    ao máximo (dentro de um `score_threshold`). Isso é crucial para lidar com
    exames que possuem múltiplas aquisições válidas (ex: 'VOLUME STD' e
    'VOLUME STD 2').

    Args:
        temp_dir (str): O caminho para a pasta raiz onde o ZIP foi extraído,
                        contendo subpastas de séries DICOM.

    Returns:
        list[dict]: Uma lista de dicionários. Cada dicionário representa uma
                    série vencedora e contém as chaves:
                    - 'path' (str): O caminho absoluto para a pasta da série.
                    - 'protocol_name' (str): O nome do protocolo extraído dos
                                              metadados DICOM.
    Exits:
        sys.exit(1): Se nenhuma pasta com arquivos .dcm válidos for encontrada,
                     ou se nenhuma série atingir um score viável.
    """

    logging.info(
        f"🔎 Analisando séries dentro de '{temp_dir}' para seleção inteligente..."
    )

    candidate_series = []

    for root, dirs, files in os.walk(temp_dir):
        dcm_files = [f for f in files if f.lower().endswith(".dcm")]
        if not dcm_files:
            continue

        file_count = len(dcm_files)
        logging.info(
            f"  Encontrada pasta de série: '{os.path.basename(root)}' (contém {file_count} arquivos .dcm)"
        )

        first_dcm_path = os.path.join(root, dcm_files[0])
        try:

            ds = pydicom.dcmread(first_dcm_path, stop_before_pixels=True)

            series_description = ds.get("SeriesDescription", "").upper()
            image_type = ds.get("ImageType", [])

            protocol_name = ds.get("ProtocolName", "Protocolo_Nao_Encontrado")

            candidate_series.append(
                {
                    "path": root,
                    "file_count": file_count,
                    "description": series_description,
                    "image_type": image_type,
                    "protocol_name": str(protocol_name),
                    "score": 0,
                }
            )

        except Exception as e:
            logging.warning(
                f"  Não foi possível ler metadados de {first_dcm_path}: {e}"
            )
            continue

    if not candidate_series:
        logging.error(
            "❌ Nenhuma pasta com arquivos .dcm válidos foi encontrada no ZIP."
        )
        raise Exception("Nenhuma serie DICOM valida encontrada no ZIP")

    # --- LÓGICA DE PONTUAÇÃO  ---
    highest_score = -float("inf")

    GOOD_KEYWORDS = [
        "ARTERIAL",
        "PM",
        "SEM CONTRASTE",
        "PRE CONTRASTE",
        "TORAX/ABDOME",
        "TORAX",
        "THORAX",
        "CHEST",
        "ABDOMEN",
        "PELVIS",
        "MEDIASTINO",
        "BACIA P. MOLES",
        "SOFT",
        "PRE-CONTRASTE",
        "P.MOLES",
        "ABDOME",
        "VOLUME STD",
        "VOLUME_STD",
    ]

    BAD_KEYWORDS = [
        "COR",
        "SCOUT",
        "SAG",
        "LOCALIZER",
        "TOPOGRAM",
        "CALIBRATION",
        "P.OSSEA",
        "BONE",
        "DOSE",
        "SECONDARY",
        "MPR",
        "MIP",
        "RECON",
        "DERIVED",
        "OSSO",
        "BONE",
    ]

    logging.info("  Calculando pontuação para cada série candidata...")
    for series in candidate_series:
        score = 0
        desc = series["description"]
        img_type = series["image_type"]

        for keyword in GOOD_KEYWORDS:
            if keyword in desc:
                score += 10

        for keyword in BAD_KEYWORDS:
            if keyword in desc:
                score -= 1000

        if "ORIGINAL" in img_type and "PRIMARY" in img_type:
            score += 5
        if "AXIAL" in img_type:
            score += 15

        score += series["file_count"] / 100.0

        series["score"] = score

        logging.info(
            f"    - Série '{os.path.basename(series['path'])}' (Desc: '{desc}') - Pontuação: {score:.2f}"
        )

        if score > highest_score:
            highest_score = score

    score_threshold = highest_score - 1.0

    relevant_series_list = []
    for series in candidate_series:
        if series["score"] >= score_threshold:
            relevant_series_list.append(
                {"path": series["path"], "protocol_name": series["protocol_name"]}
            )

    if not relevant_series_list:
        logging.error(
            "❌ Não foi possível determinar a melhor série para processamento (score muito baixo)."
        )
        raise Exception(
            "Nenhuma série relevante encontrada após pontuação (score muito baixo)"
        )

    logging.info(
        f"🏆 {len(relevant_series_list)} série(s) selecionada(s) para processamento (Score >= {score_threshold:.2f}):"
    )
    for series in relevant_series_list:
        logging.info(
            f"   -> {os.path.basename(series['path'])} (Protocolo: {series['protocol_name']})"
        )

    return relevant_series_list


def run_command(command_list, log_message):
    """
    Executa um comando de subprocesso com logging robusto e tratamento de erros.

    Esta é uma função *wrapper* para `subprocess.run()`. Ela padroniza a
    execução de comandos externos (como `gdcmconv`, `dcm2niix`,
    `TotalSegmentator`) no ambiente do Batch.

    Recursos principais:
    - Loga a `log_message` antes de iniciar.
    - Captura e loga `stdout` e `stderr` do comando.
    - Garante que as pastas de saída (`-o`) existam antes da execução.
    - Limpa a pasta de saída do `dcm2niix` para evitar contaminação.
    - Força o script a sair com `sys.exit(1)` se o comando falhar,
      notificando o AWS Batch sobre a falha do Job.

    Args:
        command_list (list[str]): A lista de argumentos do comando.
                                  (ex: ["dcm2niix", "-o", "./out", "./in"]).
        log_message (str): Uma mensagem informativa para logar *antes* de
                           executar o comando.

    Returns:
        None

    Exits:
        sys.exit(1): Se o comando retornar um código de saída não-zero
                     (`CalledProcessError`) ou se o executável do comando
                     não for encontrado no PATH (`FileNotFoundError`).
    """
    logging.info(log_message)
    try:

        if "-o" in command_list:
            output_folder = command_list[command_list.index("-o") + 1]

            if command_list[0] == "dcm2niix" or command_list[0] == "gdcmconv":

                if command_list[0] == "gdcmconv":
                    output_folder = os.path.dirname(output_folder)

                if os.path.exists(output_folder):

                    if command_list[0] == "dcm2niix":
                        shutil.rmtree(output_folder)

                os.makedirs(output_folder, exist_ok=True)

            elif command_list[0] == "TotalSegmentator":
                os.makedirs(output_folder, exist_ok=True)

        result = subprocess.run(
            command_list, check=True, capture_output=True, text=True, encoding="utf-8"
        )

        logging.info(f"✅ Sucesso: {command_list[0]}")
        if result.stdout:
            logging.info(result.stdout)
        if result.stderr:
            logging.warning(result.stderr)

    except subprocess.CalledProcessError as e:
        logging.error(
            f"❌ Erro ao executar {command_list[0]} (Código de saída: {e.returncode}):"
        )
        if e.stdout:
            logging.info(e.stdout)
        if e.stderr:
            logging.error(e.stderr)
        raise e
    except FileNotFoundError:
        logging.error(f"❌ ERRO: Comando '{command_list[0]}' não encontrado.")
        logging.error(
            "   Verifique se a ferramenta está instalada e se o PATH do sistema está configurado corretamente."
        )
        raise e
    except Exception as e:
        logging.error(
            f"❌ Erro inesperado ao executar {command_list[0]}: {e}", exc_info=True
        )
        raise e


def sanitize_foldername(name):
    """
    Limpa e padroniza uma string para ser um nome de pasta seguro.

    Remove caracteres ilegais em sistemas de arquivos e no S3
    (ex: '<', '>', ':', '/', '\', '|', '?', '*'), substitui espaços
    por underscores (`_`), remove `.` ou `_` do início/fim e converte
    o resultado para maiúsculas.

    Isso garante que o `ProtocolName` possa ser usado com segurança como
    parte de um caminho de pasta ou chave S3.

    Args:
        name (str): A string de entrada (ex: "TORAX / C/ CONTRASTE").

    Returns:
        str: A string limpa (ex: "TORAX_C_CONTRASTE"). Retorna
             "Protocolo_Desconhecido" se a entrada não for uma string
             ou se a limpeza resultar em uma string vazia.
    """
    if not isinstance(name, str):
        logging.warning(
            f"  Nome do protocolo não é string ({name}), usando nome padrão."
        )
        return "Protocolo_Desconhecido"

    logging.debug(f"  Sanitizing name: '{name}'")
    illegal_chars = ["<", ">", ":", '"', "/", "\\", "|", "?", "*"]
    safe_name = str(name)
    for char in illegal_chars:
        safe_name = safe_name.replace(char, "")
    safe_name = safe_name.replace(" ", "_")
    safe_name = safe_name.strip("._")
    if not safe_name:
        logging.warning(
            "  Nome do protocolo ficou vazio após limpeza, usando nome padrão."
        )
        return "Protocolo_Desconhecido"
    return safe_name.upper()


def get_rois_for_protocol(protocol_name_str):
    """
    Define a lista de ROIs para segmentação com base no nome do protocolo.

    Esta função aplica a lógica de negócio principal do pipeline: decidir
    *quais* estruturas anatômicas devem ser segmentadas.

    Lógica Atual:
    - Se o protocolo contiver "LOMBAR", "LUMBAR" ou "ABDOME", segmenta
    apenas a `"aorta"`.
    - Para todos os outros casos (assumidos como torácicos ou de corpo
    inteiro), segmenta os 3 vasos principais: `"aorta"`,
    `"brachiocephalic_trunk"` e `"subclavian_artery_left"`.

    Args:
        protocol_name_str (str): O nome do protocolo extraído dos
                                metadados DICOM (ex: "ANGIO TORAX").

    Returns:
        list[str]: Uma lista de strings, onde cada string é um ID de ROI
                válido para o comando `TotalSegmentator --roi_subset`.
    """
    logging.info(f"  Definindo ROIs para o protocolo: '{protocol_name_str}'")

    pn_upper = protocol_name_str.upper()

    if "LOMBAR" in pn_upper or "LUMBAR" in pn_upper or "ABDOME" in pn_upper:
        logging.info(
            f"  -> Protocolo identificado como Lombar/Abdome. Segmentando apenas Aorta."
        )
        return ["aorta"]

    logging.info(f"  -> Protocolo Torácico/Padrão. Segmentando Aorta + Troncos.")
    return ["aorta", "brachiocephalic_trunk", "subclavian_artery_left"]


def preprocess_reduce_resolution(nifti_path, target_resolution=(2.5, 2.5, 2.5)):
    """
    Reduz a resolução da imagem para 2.5mm para economizar memória e melhorar a performance
    em exames gigantes, mantendo qualidade superior ao modo --fast (3.0mm).
    """
    try:
        logging.warning(
            f"⚠️ DETECTADO EXAME GIGANTE. Reduzindo resolução para {target_resolution}mm..."
        )
        img = nib.load(nifti_path)

        resampled_img = nibabel.processing.resample_to_output(
            img, voxel_sizes=target_resolution, order=1
        )

        new_filename = nifti_path.replace(".nii.gz", "_lowres.nii.gz")
        nib.save(resampled_img, new_filename)

        logging.info(f"✅ Imagem otimizada salva: {os.path.basename(new_filename)}")
        return new_filename
    except Exception as e:
        logging.error(f"❌ Erro na redução: {e}. Vou arriscar com a original.")
        return nifti_path


def main():
    """
    Orquestra o pipeline completo de segmentação no AWS Batch.

    Fluxo de Execução:
    1.  **Leitura de ENV:** Lê as variáveis de ambiente injetadas pelo
        AWS Batch (ex: `INPUT_S3_KEY`, `OUTPUT_S3_BUCKET`, `EVENT_BUS_NAME`).
    2.  **Download e Extração:** Baixa o arquivo ZIP do S3 de entrada e
        o descompacta no sistema de arquivos efêmero (`/tmp`).
    3.  **Seleção de Séries:** Chama `find_relevant_series_list()` para
        identificar todas as séries válidas para processamento.
    4.  **Loop de Processamento (por série):**
        a.  Chama `gdcmconv` (via `run_command`) para descomprimir cada
            arquivo .dcm da série (ex: de JPEG-LS para raw).
        b.  Chama `dcm2niix` (via `run_command`) para converter a pasta de
            DICOMs descomprimidos em um único arquivo NIfTI (.nii.gz).
        c.  Chama `get_rois_for_protocol()` para definir as ROIs com base
            no `ProtocolName` da série.
        d.  Chama `TotalSegmentator` (via `run_command`) para gerar as
            máscaras de segmentação NIfTI para as ROIs solicitadas.
        e.  Faz o upload das máscaras NIfTI geradas para o S3 de saída,
            em uma subpasta nomeada com o `safe_protocol_name`
            (ex: `.../resultados/segmentacoes/NOME_DO_PROTOCOLO/aorta.nii.gz`).
    5.  **Notificação:** Se pelo menos um arquivo foi salvo, dispara um
        único evento "SegmentacaoProntaParaAnalise" para o EventBridge,
        contendo o caminho *raiz* das segmentações no S3.
    6.  **Limpeza:** O bloco `finally` garante que todo o conteúdo em `/tmp`
        seja removido, liberando espaço em disco, mesmo que ocorra um erro.

    Exits:
        sys.exit(1): Se qualquer etapa crítica falhar (ex: falha na leitura
                     das ENVs, falha em `run_command`, ou se nenhum arquivo
                     de segmentação for gerado no final).
    """
    logging.info("--- INICIANDO JOB DE SEGMENTAÇÃO NO AWS BATCH (MODO MULTI-SÉRIE) ---")

    try:
        input_bucket = os.environ["INPUT_S3_BUCKET"]
        input_key = os.environ["INPUT_S3_KEY"]
        output_bucket = os.environ["OUTPUT_S3_BUCKET"]
        exame_type = os.environ["EXAME_TYPE"]
        event_bus_name = os.environ["EVENT_BUS_NAME"]
        exame_id = os.environ["EXAME_ID"]
        error_prefix = os.environ["ERROR_PREFIX"]

    except KeyError as e:
        logging.error(
            f"❌ ERRO CRÍTICO: Variável de ambiente não definida: {e}! O Job não pode continuar."
        )
        logging.error(
            " Verifique a configuração do 'Transformador de Entrada' no EventBridge."
        )
        sys.exit(1)

    logging.info("=" * 60)
    logging.info(f"🆔 EXAME ID SENDO PROCESSADO: {exame_id}")
    logging.info(f"📋 TIPO DE EXAME: {exame_type}")
    logging.info(f"📂 INPUT KEY: {input_key}")
    logging.info("=" * 60)

    input_directory = os.path.dirname(input_key)

    output_prefix_root = os.path.join(input_directory, "resultados", "segmentacoes")
    logging.info(
        f"Pasta raiz de saída definida para: s3://{output_bucket}/{output_prefix_root}/"
    )

    zip_filename = os.path.basename(input_key)
    temp_zip_path = f"/tmp/{zip_filename}"
    temp_dicom_dir = "/tmp/dicom_work"

    temp_nifti_base_dir = "/tmp/nifti_output"
    temp_segmentation_base_dir = "/tmp/segmentation_output"
    temp_decompressed_base_dir = "/tmp/decompressed"

    if os.path.exists(temp_dicom_dir):
        shutil.rmtree(temp_dicom_dir)
    if os.path.exists(temp_nifti_base_dir):
        shutil.rmtree(temp_nifti_base_dir)
    if os.path.exists(temp_segmentation_base_dir):
        shutil.rmtree(temp_segmentation_base_dir)
    if os.path.exists(temp_decompressed_base_dir):
        shutil.rmtree(temp_decompressed_base_dir)
    os.makedirs(temp_dicom_dir, exist_ok=True)

    try:

        logging.info(f"🔄 Baixando '{input_key}' do balde '{input_bucket}'...")
        s3_client.download_file(input_bucket, input_key, temp_zip_path)

        logging.info(f"🔄 Descompactando para '{temp_dicom_dir}'...")
        with zipfile.ZipFile(temp_zip_path, "r") as zip_ref:
            zip_ref.extractall(temp_dicom_dir)
        logging.info("✅ Descompactação concluída!")

        list_of_series_to_process = find_relevant_series_list(temp_dicom_dir)

        if not list_of_series_to_process:

            logging.error("Nenhuma série retornada. Encerrando.")
            raise Exception("Nenhuma série retornada pela find_relevant_series_list")

        logging.info(
            f"🚀 Iniciando loop de processamento para {len(list_of_series_to_process)} séries..."
        )

        # --- INÍCIO DO LOOP PRINCIPAL ---
        files_uploaded_count_total = 0

        for i, series_info in enumerate(list_of_series_to_process):

            series_path = series_info["path"]
            protocol_name = series_info["protocol_name"]

            # --- ETAPA 2.5: Descomprimir a Série (Correção JPEG-LS) ---

            logging.info(
                f"🔄 [EXAME: {exame_id}] [Série {i+1}] Descomprimindo arquivos DICOM (pode demorar)..."
            )

            temp_decompressed_dir = os.path.join(
                temp_decompressed_base_dir, f"series_{i}"
            )
            os.makedirs(temp_decompressed_dir, exist_ok=True)

            file_count = 0

            for root, _, files in os.walk(series_path):
                for file in files:
                    if file.lower().endswith(".dcm"):
                        file_count += 1
                        input_file_path = os.path.join(root, file)
                        output_file_path = os.path.join(temp_decompressed_dir, file)

                        gdcm_cmd = [
                            "gdcmconv",
                            "--raw",
                            "-i",
                            input_file_path,
                            "-o",
                            output_file_path,
                        ]

                        run_command(
                            gdcm_cmd, f"🔄 [Série {i+1}] Descomprimindo {file}..."
                        )

            logging.info(
                f"✅ [Série {i+1}] Descompressão concluída. {file_count} arquivos processados."
            )

            safe_protocol_name = sanitize_foldername(protocol_name)

            logging.info(
                f"--- [SÉRIE {i+1}/{len(list_of_series_to_process)}] Processando: {safe_protocol_name} ---"
            )

            current_nifti_dir = os.path.join(temp_nifti_base_dir, f"series_{i}")
            current_seg_dir = os.path.join(temp_segmentation_base_dir, f"series_{i}")
            output_nifti_name = "converted_image"
            nifti_file_path = os.path.join(
                current_nifti_dir, output_nifti_name + ".nii.gz"
            )

            dcm2niix_cmd = [
                "dcm2niix",
                "-z",
                "y",
                "-o",
                current_nifti_dir,
                "-f",
                output_nifti_name,
                temp_decompressed_dir,
            ]
            run_command(
                dcm2niix_cmd,
                f"🔄 [Série {i+1}] Convertendo DICOM para NIfTI (dcm2niix)...",
            )

            if not os.path.exists(nifti_file_path):
                logging.error(
                    f"Arquivo NIfTI não encontrado em: {nifti_file_path}. Pulando esta série."
                )
                continue

            rois_de_interesse = get_rois_for_protocol(protocol_name)

            image_to_process = nifti_file_path

            try:

                img_obj = nib.load(nifti_file_path)
                z_slices = img_obj.shape[2]
                logging.info(f"📏 Tamanho do exame: {z_slices} fatias.")

                if z_slices > 600:

                    image_to_process = preprocess_reduce_resolution(nifti_file_path)
                else:

                    logging.info(
                        "👍 Tamanho seguro. Processando com qualidade ORIGINAL."
                    )

            except Exception as e:
                logging.warning(f"Erro ao verificar fatias ({e}). Usando original.")

            totalseg_cmd = [
                "TotalSegmentator",
                "-i",
                nifti_file_path,
                "-o",
                current_seg_dir,
                "--roi_subset",
            ] + rois_de_interesse

            run_command(totalseg_cmd, f"🚀 [Série {i+1}] Rodando TotalSegmentator...")

            output_s3_key_prefix = os.path.join(output_prefix_root, safe_protocol_name)

            try:
                segmentation_files = os.listdir(current_seg_dir)
                logging.info(
                    f"📤 [Série {i+1}] Encontrados {len(segmentation_files)} arquivos de segmentação. Fazendo upload para s3://{output_bucket}/{output_s3_key_prefix}/"
                )
            except FileNotFoundError:
                logging.warning(
                    f"⚠️ Pasta de segmentação não foi criada: {current_seg_dir}. Nenhum arquivo para upload."
                )
                continue

            files_uploaded_this_series = 0
            try:
                for filename in segmentation_files:
                    if filename.endswith(".nii.gz"):
                        local_file_path = os.path.join(current_seg_dir, filename)

                        output_s3_key = os.path.join(output_s3_key_prefix, filename)

                        s3_client.upload_file(
                            local_file_path, output_bucket, output_s3_key
                        )
                        logging.info(
                            f"  -> Upload de '{filename}' para '{safe_protocol_name}' concluído."
                        )
                        files_uploaded_this_series += 1
            except Exception as e:
                logging.error(
                    f"  -> ❌ Erro durante o upload da série {safe_protocol_name}: {e}"
                )

            if files_uploaded_this_series == 0:
                logging.warning(
                    f"⚠️ Nenhuma segmentação .nii.gz foi gerada ou salva para a série '{safe_protocol_name}'."
                )

            files_uploaded_count_total += files_uploaded_this_series
            logging.info(
                f"--- [SÉRIE {i+1}/{len(list_of_series_to_process)}] Concluída ---"
            )

        if files_uploaded_count_total == 0:
            raise Exception(
                "O pipeline rodou, mas NENHUM arquivo de segmentação foi gerado ou salvo no S3."
            )

        logging.info(
            "📤 Disparando evento 'SegmentacaoProntaParaAnalise' (apontando para a pasta raiz)..."
        )

        uri_da_pasta_de_segmentacao = f"s3://{output_bucket}/{output_prefix_root}/"

        next_payload = {
            "EXAME_ID": exame_id,
            "URI_OF_SEGMENTED_FILES": uri_da_pasta_de_segmentacao,
            "EXAM_TYPE": exame_type,
        }

        eb_client.put_events(
            Entries=[
                {
                    "EventBusName": event_bus_name,
                    "Source": "radiolytics.segmentator",
                    "DetailType": "SegmentacaoProntaParaAnalise",
                    "Detail": json.dumps(next_payload),
                }
            ]
        )
        logging.info("✅ Evento enviado para o Analisador.")

    except Exception as e:
        msg = f"Falha GERAL no processamento do Job. Erro: {e}"
        handle_processing_failure(input_bucket, input_key, error_prefix, exame_id, msg)

    finally:

        logging.info(f"🧹 Limpando pastas de trabalho temporárias...")
        if os.path.exists(temp_dicom_dir):
            shutil.rmtree(temp_dicom_dir)
        if os.path.exists(temp_nifti_base_dir):
            shutil.rmtree(temp_nifti_base_dir)
        if os.path.exists(temp_segmentation_base_dir):
            shutil.rmtree(temp_segmentation_base_dir)
        if os.path.exists(temp_zip_path):
            os.remove(temp_zip_path)
        if os.path.exists(temp_decompressed_base_dir):
            shutil.rmtree(temp_decompressed_base_dir)

    logging.info(
        f"🎉 Pipeline de segmentação (multi-série) concluído com sucesso! {files_uploaded_count_total} arquivos salvos."
    )


if __name__ == "__main__":
    main()
