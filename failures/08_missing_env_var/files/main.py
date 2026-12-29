from fastapi import FastAPI
import os

APP_ENV = os.environ["APP_ENV"]
app = FastAPI()

@app.get("/")
def home():
    return {"status": "running"}

@app.get("/add")
def add(a: int, b: int):
    return {"result": a + b}