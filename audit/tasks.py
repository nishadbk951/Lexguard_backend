import os
import time
import fitz  # PyMuPDF
from celery import shared_task
from google import genai
from google.genai import types
from langchain_text_splitters import RecursiveCharacterTextSplitter
from django.db import transaction

from .models import Document, DocumentChunk


def chunk_pdf_from_storage(doc):
    
    with doc.file.open("rb") as f:
        pdf_bytes = f.read()

    pdf_doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=900,
        chunk_overlap=180,
        separators=["\n\n", "\n", ". ", " ", ""]
    )

    chunks = []
    for page_num in range(len(pdf_doc)):
        page_text = pdf_doc[page_num].get_text("text").strip()
        if not page_text:
            continue

        actual_page = page_num + 1
        page_chunks = text_splitter.split_text(page_text)
        for chunk_text in page_chunks:
            tagged_content = f"[{doc.doc_type} | Page {actual_page}]\n{chunk_text.strip()}"
            chunks.append({
                "page_number": actual_page,
                "content": tagged_content
            })

    return chunks


def generate_batch_embeddings(chunks):
    
    chunk_texts = [c["content"] for c in chunks]
    all_embeddings = []
    batch_size = 80

    for i in range(0, len(chunk_texts), batch_size):
        batch = chunk_texts[i : i + batch_size]

        
        if i > 0:
            print("Waiting 62 seconds to respect Gemini Free Tier rate limit...")
            time.sleep(62)

        
        for attempt in range(1, 4):
            try:
                
                fresh_client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
                response = fresh_client.models.embed_content(
                    model="gemini-embedding-001",
                    contents=batch,
                    config=types.EmbedContentConfig(output_dimensionality=768),
                )
                all_embeddings.extend([e.values for e in response.embeddings])
                break
            except Exception as e:
                if attempt == 3:
                    raise e
                if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                    print(f"Rate limit hit (attempt {attempt}/3). Sleeping 62 seconds...")
                    time.sleep(62)
                else:
                    print(f"Network error '{e}' (attempt {attempt}/3). Retrying in 5 seconds...")
                    time.sleep(5)

    return all_embeddings


@shared_task
def process_document_task(document_id):
    
    try:
        doc = Document.objects.get(id=document_id)
    except Document.DoesNotExist:
        print(f"Document {document_id} not found.")
        return

    try:
        chunks = chunk_pdf_from_storage(doc)
        if not chunks:
            doc.status = "FAILED"
            doc.error_message = "No readable text found in the PDF."
            doc.save(update_fields=["status", "error_message"])
            return

        embeddings = generate_batch_embeddings(chunks)

        chunk_objects = [
            DocumentChunk(
                document=doc,
                content=chunks[i]["content"],
                page_number=chunks[i]["page_number"],
                embedding=embeddings[i]
            )
            for i in range(len(chunks))
        ]

        with transaction.atomic():
            DocumentChunk.objects.bulk_create(chunk_objects)
            doc.status = "READY"
            doc.error_message = ""
            doc.save(update_fields=["status", "error_message"])

        print(f"Successfully processed Document {document_id} ({len(chunks)} chunks).")

    except Exception as e:
        doc.status = "FAILED"
        doc.error_message = str(e)
        doc.save(update_fields=["status", "error_message"])
        print(f"Failed processing Document {document_id}: {e}")