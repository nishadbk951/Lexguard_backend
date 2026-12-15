# Lexguard Backend — Contract & Policy Compliance Auditor

**Lexguard** is a multi-tenant AI compliance backend built with **Django**, **Django REST Framework**, and **Celery**. Organizations can upload internal company policies and vendor contracts (PDFs) to automatically detect clause conflicts, missing terms, and compliance risks with exact page citations.

- **Live Web App:** https://lexguard-frontend-eta.vercel.app
- **Live Backend API:** https://lexguard-backend-7135.onrender.com

> **Note for Reviewers:** The application is live and ready to test directly using the link above. Local setup is only required if you want to run the codebase on your own machine.

---

## How It Works

1. **AI Document Validation (Upload Gatekeeper):** When a user uploads a PDF, the system first validates the document category using an LLM before running any heavy processing. It verifies that a genuine **Company Policy** is uploaded in the policy slot and a valid **Contract** in the contract slot—automatically rejecting unrelated files (such as resumes or random PDFs).
2. **Secure Cloud Storage:** Validated PDFs are uploaded to **AWS S3**, keeping the application server stateless and persistent across deployments.
3. **Async Background Processing:** **Celery** (with **Redis**) handles text extraction and indexing asynchronously so API requests never time out.
4. **Chunking & Hybrid Retrieval:** **PyMuPDF** extracts text with page numbers, splits content into chunks, and generates vector embeddings. Relevant clauses are retrieved using hybrid search, Reciprocal Rank Fusion (RRF), and reranking.
5. **Structured Risk Audit & Controlled Chat:** **Gemini / Groq LLMs** compare contract terms against company policies to produce a structured risk report (`High`, `Medium`, `Low`) with page citations, followed by a context-grounded compliance chat.

---

## Key Features

- **Pre-Audit Document Classification:** Blocks invalid or misclassified PDFs at upload time so only genuine policies and contracts enter the RAG pipeline.
- **Multi-Tenant Data Isolation:** Every user, team member, policy, and audit record is scoped to a specific organization (`CompanyDetails`) via foreign keys. Company admins can add employees to their workspace, and users can strictly access only their own organization's data.
- **Role-Based Access Control (RBAC):**
  - `SUPER_ADMIN`: Monitors registered organizations and platform-wide audit activity.
  - `ADMIN`: Manages company workspace, team members, policies, and audits.
  - `EMPLOYEE`: Uploads contracts for auditing and queries company compliance rules.
- **Controlled AI & Citation Guardrails:** Prompts are strictly grounded in the retrieved document chunks to prevent hallucinations. Casual messages (e.g., *"Hello, how are you?"*) are handled naturally without triggering unnecessary vector searches, while policy/contract questions return answers backed by exact page numbers.

---


---

## Engineering Challenges & Solutions

- **Preventing Invalid Uploads & AI Hallucinations:** Running RAG directly on unverified user uploads wastes API tokens and produces unreliable outputs. To solve this, a lightweight LLM gatekeeper validates whether uploaded PDFs are genuine policies or contracts before indexing. Retrieval accuracy is enforced via hybrid search, RRF fusion, reranking, and strict prompt grounding tied to PyMuPDF page metadata.
- **Non-Blocking PDF Processing Under 512 MB RAM:** Parsing PDFs, generating embeddings, and running LLM audits synchronously caused HTTP timeouts, while default multi-process Celery (`prefork`) and Gunicorn workers triggered `SIGKILL` out-of-memory crashes on Render's 512 MB tier. Moving audits to an async Celery + Upstash Redis queue and tuning execution (`--pool=solo --without-gossip --without-mingle --without-heartbeat` alongside `--workers 1 --threads 2`) resolved both timeouts and OOM crashes.
- **Multi-Tenant Data Isolation:** To ensure organizations cannot access each other's policies or audit history, all user, document, and audit models are strictly scoped to `CompanyDetails` via UUID foreign keys and enforced at the API permission layer.

## Tech Stack

- **Backend:** Python, Django, Django REST Framework (DRF)
- **Authentication:** SimpleJWT (Bearer Token Authentication)
- **Database:** PostgreSQL (Neon)
- **Background Tasks:** Celery, Redis (Upstash)
- **AI & PDF Parsing:** Gemini API, Groq API, PyMuPDF, Vector Embeddings, RRF Fusion
- **Storage & Deployment:** AWS S3, WhiteNoise, Gunicorn, Render

---

## Project Structure

```text
Lexguard_backend/
├── accounts/               # Custom User model, CompanyDetails, RBAC & JWT auth APIs
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── audit/                  # Document validation, S3 upload, Celery tasks, RAG & chat APIs
│   ├── models.py
│   ├── tasks.py
│   ├── services/           # Document classifier, chunking, RRF retrieval, reranking & prompts
│   ├── views.py
│   └── urls.py
├── config/                 # Django settings, URL routing, WSGI & Celery configuration
│   ├── settings.py
│   ├── urls.py
│   ├── wsgi.py
│   └── celery.py
├── manage.py
└── requirements.txt
```

---

## Data Models

- **`CompanyDetails`**: Stores organization ID (UUID), `name`, `is_active` status, `total_audits` count, and creation timestamp.
- **`User`**: Custom `AbstractUser` with UUID primary key, unique `email`, `full_name`, `role` (`SUPER_ADMIN`, `ADMIN`, `EMPLOYEE`), and a foreign key linking to `CompanyDetails`.
- **`Audit & Document Models`**: Stores AWS S3 file references, document types, processing states, risk findings, and page citations scoped to each company.

---

## Environment Variables

Create a `.env` file in the project root with the following variables:

```env
SECRET_KEY=your-django-secret-key
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1,.onrender.com
DATABASE_URL=postgresql://user:password@host:5432/dbname
FRONTEND_URL=http://localhost:5173
REDIS_URL=redis://localhost:6379/0
AWS_ACCESS_KEY_ID=your-aws-access-key
AWS_SECRET_ACCESS_KEY=your-aws-secret-key
AWS_STORAGE_BUCKET_NAME=your-s3-bucket-name
AWS_S3_REGION_NAME=ap-southeast-2
GEMINI_API_KEY=your-gemini-api-key
GROQ_API_KEY=your-groq-api-key
```

---

## Local Development Setup

1. **Clone the repository and navigate to the project folder:**
   ```bash
   cd Lexguard_backend
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python -m venv venv
   venv\Scripts\activate        # Windows
   source venv/bin/activate     # macOS/Linux
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure `.env` and apply database migrations:**
   ```bash
   python manage.py migrate
   python manage.py createsuperuser
   ```

5. **Start the Django server and Celery worker (in separate terminals):**
   ```bash
   # Terminal 1: API Server
   python manage.py runserver

   # Terminal 2: Background Task Worker
   celery -A config worker --pool=solo -l info
   ```
