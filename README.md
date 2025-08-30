rsync -avz --progress \
  --exclude 'venv/' \
  --exclude '__pycache__/' \
  -e "ssh -i ~/.ssh/heatmap_do" \
  ./  heatmap@206.189.79.36:/home/heatmap/heatmaps_analysis/