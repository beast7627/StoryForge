$directories = @('models/base','models/adapters','models/versions','models/configs','datasets/raw','datasets/processed','datasets/approved','datasets/evaluation','projects','storage/temporary','storage/cache','storage/thumbnails','storage/logs','experiments','config','docker')
foreach ($directory in $directories) { New-Item -ItemType Directory -Force -Path $directory | Out-Null }
Write-Host 'StoryForge data directories are ready.'
