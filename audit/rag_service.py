import os
import json
from google import genai
from google.genai import types
from groq import Groq
from pgvector.django import CosineDistance
from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank
from .models import DocumentChunk


gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))


def analyze_and_route_query(question_text, chat_history=None, user_name=""):
    history_block = ""
    if chat_history:
        formatted_turns = [
            f"{turn['role'].upper()}: {turn['content']}" for turn in chat_history[-4:]
        ]
        history_block = "Recent Conversation:\n" + "\n".join(formatted_turns) + "\n\n"

    user_label = user_name if user_name else "there"

    prompt = f"""
You are the Smart Receptionist and Legal Query Router for a B2B Contract & Policy Compliance Audit tool.
Logged-in User's Name: "{user_label}"
{history_block}Current User Message: "{question_text}"

Classify the Current User Message into EXACTLY ONE of these 4 intents:

1. "GREETING": Casual greetings, pleasantries, or small talk about the assistant (e.g., "Hi", "Hello", "Good morning", "How are you?", "Who are you?").
   - Action: Write a warm, polite, natural reply in `chat_reply` addressing the user by name ({user_label}) if appropriate, and briefly invite them to ask compliance questions about their Policy and Contract.

2. "CLARIFY": The user wants a simpler, shorter, or clearer explanation of the AI's previous audit response in `Recent Conversation` (e.g., "give me easy english", "explain simply", "summarize that", "what does that mean in simple words?").
   - Action: Read the previous assistant audit response in `Recent Conversation` and rewrite its core meaning in 2-3 very simple, plain-English sentences in `chat_reply` so a non-lawyer can easily understand it. (If there is no previous audit in `Recent Conversation`, politely ask them to ask a contract/policy question first).

3. "OFF_TOPIC": Questions or random words completely unrelated to legal contracts, company policies, compliance, or business agreements (e.g., "aquarium", "cricket score", "weather", "write a poem", "python code").
   - Action: Politely decline in `chat_reply`, stating that you are specialized strictly in auditing the uploaded Company Policy and Client Contract.

4. "AUDIT": Any genuine question asking to check, compare, find, or verify rules, clauses, risks, dates, fees, or terms in the Company Policy and/or Client Contract.
   - Action:
     - Rewrite the question into a clear standalone legal question (resolving pronouns using `Recent Conversation` if needed).
     - Generate legal search synonyms/terms likely to appear in formal contracts and policies, joined with OR (e.g., termination OR "termination for convenience" OR notice OR cancellation).

Return ONLY valid JSON in this exact format:
{{
  "intent": "GREETING" | "CLARIFY" | "OFF_TOPIC" | "AUDIT",
  "chat_reply": "Filled ONLY for GREETING, CLARIFY, or OFF_TOPIC. Empty string for AUDIT.",
  "standalone_question": "Filled ONLY for AUDIT. Clear standalone legal question.",
  "bm25_keywords": "Filled ONLY for AUDIT. keyword1 OR keyword2 OR \\"exact phrase\\""
}}
"""

    models_to_try = [
        os.environ.get("GROQ_PRIMARY_MODEL", "openai/gpt-oss-20b"),
        "llama-3.1-8b-instant",
    ]

    for model_name in dict.fromkeys(models_to_try):
        try:
            res = groq_client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                response_format={"type": "json_object"},
            )
            data = json.loads(res.choices[0].message.content)
            intent = data.get("intent", "AUDIT").strip().upper()
            if intent not in ["GREETING", "CLARIFY", "OFF_TOPIC", "AUDIT"]:
                intent = "AUDIT"

            return {
                "intent": intent,
                "chat_reply": data.get("chat_reply", "").strip(),
                "standalone_question": data.get("standalone_question", "").strip() or question_text,
                "bm25_keywords": data.get("bm25_keywords", "").strip() or question_text,
            }
        except Exception as e:
            print(f"Intent router fallback ({model_name}): {e}")
            continue

    return {
        "intent": "AUDIT",
        "chat_reply": "",
        "standalone_question": question_text,
        "bm25_keywords": question_text,
    }


def get_query_embedding(question_text):
    response = gemini_client.models.embed_content(
        model="gemini-embedding-001",
        contents=question_text,
        config=types.EmbedContentConfig(output_dimensionality=768),
    )
    return response.embeddings[0].values


def search_single_document(doc, bm25_query_text, query_vector, top_k=18):
    
    vector_results = list(
        DocumentChunk.objects.filter(document=doc)
        .annotate(distance=CosineDistance("embedding", query_vector))
        .order_by("distance")[:top_k]
    )

    search_vector = SearchVector("content")
    try:
        search_query = SearchQuery(bm25_query_text, search_type="websearch")
        keyword_results = list(
            DocumentChunk.objects.filter(document=doc)
            .annotate(rank=SearchRank(search_vector, search_query))
            .filter(rank__gt=0.0)
            .order_by("-rank")[:top_k]
        )
    except Exception:
        fallback_query = SearchQuery(bm25_query_text)
        keyword_results = list(
            DocumentChunk.objects.filter(document=doc)
            .annotate(rank=SearchRank(search_vector, fallback_query))
            .filter(rank__gt=0.0)
            .order_by("-rank")[:top_k]
        )

    return vector_results, keyword_results


def rrf_fusion(vector_results, keyword_results, top_n=4, k=60):
    scores = {}
    chunk_map = {}

    for rank, chunk in enumerate(vector_results, start=1):
        scores[chunk.id] = scores.get(chunk.id, 0) + (1 / (k + rank))
        chunk_map[chunk.id] = chunk

    for rank, chunk in enumerate(keyword_results, start=1):
        scores[chunk.id] = scores.get(chunk.id, 0) + (1 / (k + rank))
        chunk_map[chunk.id] = chunk

    sorted_ids = sorted(scores, key=lambda cid: scores[cid], reverse=True)
    return [chunk_map[cid] for cid in sorted_ids[:top_n]]


def get_top_chunks(doc, bm25_query_text, query_vector, top_n=4):
    vector_res, keyword_res = search_single_document(
        doc, bm25_query_text, query_vector, top_k=18
    )
    return rrf_fusion(vector_res, keyword_res, top_n=top_n)


def format_chunks(chunks):
    if not chunks:
        return "No relevant sections found in this document."
    return "\n\n".join(
        [f"[Page {chunk.page_number}]: {chunk.content}" for chunk in chunks]
    )


def compare_with_groq(question, policy_chunks, contract_chunks, chat_history=None):
    policy_context = format_chunks(policy_chunks)
    contract_context = format_chunks(contract_chunks)

    system_prompt = """
You are a strict Senior Legal Compliance Auditor.
Compare the provided COMPANY POLICY excerpts against the CLIENT CONTRACT excerpts to answer the user's question.

RISK LEVEL RULES:
- "HIGH": The contract directly violates, contradicts, or creates major financial/legal risk against the company policy.
- "MEDIUM": The contract is vague, ambiguous, or missing a requirement that the company policy mandates.
- "LOW": The contract complies with and aligns with the company policy.
- "MISMATCH": The Company Policy and Client Contract belong to completely unrelated domains/topics (e.g., an HR Leave Policy paired with a Cloud Server Lease Contract), making compliance comparison invalid.

STRICT GUIDELINES:
1. First check if the two documents belong to compatible business domains. If completely unrelated, immediately set risk_level to "MISMATCH" and explain why.
2. Base your answer ONLY on the provided excerpts. Do NOT guess or invent facts.
3. If the provided text does not contain enough information, state it clearly and set risk_level to "MEDIUM".
4. Always cite the exact page numbers from the excerpts.
5. Respond ONLY in valid JSON with this exact structure:
{
  "risk_level": "HIGH" | "MEDIUM" | "LOW" | "MISMATCH",
  "summary": "Short 2-3 sentence direct answer comparing both documents.",
  "policy_reference": {
    "pages": [3, 5],
    "details": "What the company policy requires."
  },
  "contract_reference": {
    "pages": [7],
    "details": "What the client contract states."
  },
  "recommendation": "Actionable next step for the legal/business team."
}
"""

    messages = [{"role": "system", "content": system_prompt}]

    if chat_history:
        for turn in chat_history[-4:]:
            messages.append({"role": turn["role"], "content": turn["content"]})

    user_prompt = f"""
=== COMPANY POLICY ===
{policy_context}

=== CLIENT CONTRACT ===
{contract_context}

=== USER QUESTION ===
{question}
"""
    messages.append({"role": "user", "content": user_prompt})

    completion = groq_client.chat.completions.create(
        model="openai/gpt-oss-120b",
        temperature=0.0,
        response_format={"type": "json_object"},
        messages=messages,
    )

    raw_response = completion.choices[0].message.content
    audit_json = json.loads(raw_response)
    audit_json["response_type"] = "AUDIT"
    return audit_json


def run_compliance_audit(policy_doc, contract_doc, question, chat_history=None, user_name=""):
    
    route_info = analyze_and_route_query(
        question, chat_history=chat_history, user_name=user_name
    )
    intent = route_info["intent"]

    if intent in ["GREETING", "CLARIFY", "OFF_TOPIC"]:
        return {
            "response_type": "CHAT",
            "intent": intent,
            "message": route_info["chat_reply"],
        }

    
    standalone_question = route_info["standalone_question"]
    bm25_keywords = route_info["bm25_keywords"]

    query_vector = get_query_embedding(standalone_question)

    policy_chunks = get_top_chunks(policy_doc, bm25_keywords, query_vector, top_n=4)
    contract_chunks = get_top_chunks(contract_doc, bm25_keywords, query_vector, top_n=6)

    return compare_with_groq(
        standalone_question,
        policy_chunks,
        contract_chunks,
        chat_history=chat_history,
    )