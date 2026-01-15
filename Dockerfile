# 1. A Base: Começa com Python 3.12
FROM python:3.12-slim

# 2. A Pasta de Trabalho
WORKDIR /app

# 3. Instalando Ferramentas do Linux (dcm2niix)
RUN apt-get update && apt-get install -y \
    dcm2niix \
    libgdcm-tools\
 && rm -rf /var/lib/apt/lists/*

# 4. A Instalação "Pequena" (Nossas ferramentas)
# Instala as bibliotecas leves PRIMEIRO. O Docker vai salvar (cache) esta camada.
RUN pip install --no-cache-dir pydicom nibabel boto3

# 5. A Lista de Compras do "Monstro"
# Copia o requirements.txt (que agora SÓ tem "TotalSegmentator")
COPY requirements.txt .

# 6. A Instalação "Monstro" (Este passo vai demorar!)
# Agora, em um passo SEPARADO, ele instala o TotalSegmentator e suas dependências.
# Se este passo falhar, da próxima vez o build começa DAQUI.
RUN pip install --no-cache-dir -r requirements.txt

# 7. O Código
COPY  totalseglocal.py .

# 8. O Comando
CMD ["python", "totalseglocal.py"] 
# (Trocamos para CMD como a gente já tinha alinhado)