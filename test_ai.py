
import requests

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = "qwen2.5:3b"

print("JARVIS AI connection test")
print("-" * 35)

payload = {
    "model": MODEL,
    "messages": [
        {
            "role": "system",
            "content": "You are JARVIS, a helpful personal AI assistant. Respond clearly and politely."
        },
        {
            "role": "user",
            "content": "Hello JARVIS. Introduce yourself."
        }
    ],
    "stream": False
}

try:
    response = requests.post(
        OLLAMA_URL,
        json=payload,
        timeout=180
    )

    response.raise_for_status()

    answer = response.json()["message"]["content"]

    print("\nJARVIS:", answer)
    print("\nSUCCESS: Python is connected to Ollama!")

except requests.exceptions.ConnectionError:
    print("ERROR: Ollama is not running.")

except requests.exceptions.Timeout:
    print("ERROR: Model took too long to respond.")

except requests.exceptions.RequestException as error:
    print("ERROR:", error)
