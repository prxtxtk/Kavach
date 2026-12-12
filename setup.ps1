# Windows setup script for Kavach (local prototype)
# Keeps all caches and model weights inside this repository folder (so C: is not filled).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$env:UV_CACHE_DIR = Join-Path $PSScriptRoot ".cache\uv"
$env:HF_HOME = Join-Path $PSScriptRoot "models\hf"
$env:TORCH_HOME = Join-Path $PSScriptRoot "models\torch"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"

Write-Host "1/4 Checking Python 3.12 and uv..." -ForegroundColor Cyan
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv not found. Install it from https://docs.astral.sh/uv/ or create a Python 3.12 venv manually."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    uv venv --python 3.12 .venv
}

Write-Host "2/4 Installing PyTorch (CUDA 12.8) and application dependencies..." -ForegroundColor Cyan
uv pip install --python .venv\Scripts\python.exe torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
uv pip install --python .venv\Scripts\python.exe diffusers transformers accelerate safetensors "fastapi[standard]" uvicorn numpy pillow opencv-python-headless scikit-image speechbrain soundfile cryptography python-multipart huggingface_hub qrcode trustmark

Write-Host "3/4 Checking CUDA GPU..." -ForegroundColor Cyan
.venv\Scripts\python.exe -c "import torch; print('PyTorch:', torch.__version__, 'CUDA:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU only')"

Write-Host "4/4 Downloading local model weights into models/ ..." -ForegroundColor Cyan
.venv\Scripts\python.exe -c @"
from huggingface_hub import snapshot_download
snapshot_download(
    'stable-diffusion-v1-5/stable-diffusion-inpainting',
    allow_patterns=[
        '*.json', '*.txt',
        'unet/diffusion_pytorch_model.fp16.safetensors',
        'vae/diffusion_pytorch_model.fp16.safetensors',
        'text_encoder/model.fp16.safetensors',
        'tokenizer/*', 'scheduler/*', 'feature_extractor/*', 'LICENSE*', 'README.md'
    ],
)
print('SD 1.5 inpainting weights ready.')
"@

.venv\Scripts\python.exe -c @"
import sys; sys.path.insert(0, '.')
from app import voice
voice.get_model()
print('SpeechBrain ECAPA weights ready:', voice.model_status())
"@

# Pre-fetch TrustMark Q weights via HTTP/1.1 (more reliable than urllib on Adobe CDN)
$tmDir = Join-Path $PSScriptRoot ".venv\Lib\site-packages\trustmark\models"
foreach ($f in @("trustmark_Q.yaml", "decoder_Q.ckpt", "encoder_Q.ckpt")) {
    $dst = Join-Path $tmDir $f
    if (-not (Test-Path $dst) -or (Get-Item $dst).Length -eq 0) {
        curl.exe --http1.1 -fL -C - -o $dst "https://cai-watermark.adobe.net/watermarking/trustmark-models/$f"
    }
}
.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, '.'); from app import watermark; watermark.get_tm(); print('TrustMark weights ready:', watermark.status())"

.venv\Scripts\python.exe scripts\download_cloak_models.py

Write-Host "`nSetup complete. Launch the app with:  .\start.ps1" -ForegroundColor Green
