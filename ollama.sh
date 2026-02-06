#!/bin/bash
sudo docker container stop open-webui
sudo docker container remove open-webui

sudo docker run -d -p 3000:8080 -v ollama:/root/.ollama -v open-webui:/app/backend/data --name open-webui --restart always ghcr.io/open-webui/open-webui:ollama


sleep 5


xdg-open http://localhost:3000/

