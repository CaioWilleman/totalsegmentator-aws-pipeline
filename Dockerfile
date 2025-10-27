# 1. A Base: Começa com Python 3.12 (o que a gente sabe que funciona)
FROM python:3.12-slim

# 2. A Pasta de Trabalho
WORKDIR /app

RUN mkdir log

# 3. Instalando Ferramentas do Linux (dcm2niix)
# Precisamos disso para o converter.py
RUN apt-get update && apt-get install -y \
    dcm2niix \
 && rm -rf /var/lib/apt/lists/*

# 4. A Lista de Compras
# Copia o requirements.txt (que agora tem TotalSegmentator, pydicom, nibabel)
COPY requirements.txt .

# 5. A Instalação Python (Este passo vai demorar!)
# Instala TUDO o que a gente precisa
RUN pip install --no-cache-dir -r requirements.txt

# 6. O Código
# Copia o nosso "cérebro"
COPY converter.py .

# 7. O Comando
ENTRYPOINT ["python", "converter.py"]