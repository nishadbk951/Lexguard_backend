import os
import json
import fitz  # PyMuPDF
from groq import Groq

from django.db import transaction
from django.db.models import F
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status

from accounts.models import CompanyDetails
from .models import Document, AuditSession, AuditMessage
from .serializers import DocumentSerializer
from .rag_service import run_compliance_audit
from .tasks import process_document_task

groq_client = Groq(api_key=os.environ.get("GROQ_API_KEY"))


def verify_document_with_groq(uploaded_file, expected_type):
    uploaded_file.seek(0)
    pdf_doc = fitz.open(stream=uploaded_file.read(), filetype="pdf")

    sample_text = ""
    for page in pdf_doc[:2]:
        sample_text += page.get_text("text")

    if not sample_text.strip():
        return False, "Could not extract text. Scanned image PDFs are not supported."

    if expected_type == "POLICY":
        criteria = (
            "A valid Company Policy contains internal company rules, compliance standards, "
            "or guidelines (e.g., HR Policy, IT Security Policy, Vendor Code of Conduct). "
            "REJECT client contracts, agreements between two parties, resumes, or invoices."
        )
    else:
        criteria = (
            "A valid Contract or Agreement MUST be a legally binding deal between two or more "
            "specific parties (e.g., MSA, NDA, Service Agreement, SOW) containing mutual obligations, "
            "payment terms, liability clauses, or signature blocks. "
            "REJECT internal company policies, HR handbooks, resumes, or invoices."
        )

    primary_model = os.environ.get("GROQ_PRIMARY_MODEL", "openai/gpt-oss-20b")
    models_to_try = list(dict.fromkeys([primary_model, "qwen/qwen3.8-27b"]))

    prompt = f"""
    You are a strict Document Gatekeeper.
    The user uploaded this file into the '{expected_type}' section.

    Definition & Rules for valid {expected_type}: {criteria}

    Analyze the text below and return ONLY a valid JSON object in this exact format:
    {{
        "is_valid": true or false,
        "reason": "If false, explain in 1 short sentence what this document actually is (e.g., 'This appears to be a contract, not a company policy'). If true, write 'Valid {expected_type.lower()}'."
    }}

    Document Text:
    {sample_text[:3000]}
    """

    for model_name in models_to_try:
        try:
            chat_completion = groq_client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.0,
                response_format={"type": "json_object"},
            )
            result = json.loads(chat_completion.choices[0].message.content)
            return result["is_valid"], result["reason"]
        except Exception as e:
            print(f"Groq model {model_name} failed: {e}")
            continue

    raise Exception("AI verification service is temporarily unavailable. Please try again.")


def get_or_create_active_session(user, policy_doc, contract_doc):
    if not policy_doc or not contract_doc:
        return None

    session = AuditSession.objects.filter(
        user=user,
        policy=policy_doc,
        contract=contract_doc,
        status="ACTIVE"
    ).first()

    if not session:
        AuditSession.objects.filter(user=user, status="ACTIVE").delete()
        session = AuditSession.objects.create(
            company=user.company,
            user=user,
            policy=policy_doc,
            contract=contract_doc,
            status="ACTIVE"
        )
    return session


class DocumentUploadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = request.user.company
        policy_doc = Document.objects.filter(
            company=company, doc_type="POLICY", is_active=True
        ).first()
        contract_doc = Document.objects.filter(
            company=company, doc_type="CONTRACT", uploaded_by=request.user, is_active=True
        ).first()

        chat_history = []
        session = get_or_create_active_session(request.user, policy_doc, contract_doc)
        if session:
            for msg in session.messages.all():
                if msg.sender == "USER":
                    chat_history.append({"sender": "USER", "text": msg.question})
                else:
                    chat_history.append({"sender": "AI", "result": msg.response_data})

        return Response({
            "role": request.user.role,
            "policy": DocumentSerializer(policy_doc).data if policy_doc else None,
            "contract": DocumentSerializer(contract_doc).data if contract_doc else None,
            "session_id": str(session.id) if session else None,
            "chat_history": chat_history,
        }, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = DocumentSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        doc_type = serializer.validated_data["doc_type"]

        if request.user.role == "EMPLOYEE" and doc_type == "POLICY":
            return Response(
                {"error": "Employees cannot upload or change the Company Policy."},
                status=status.HTTP_403_FORBIDDEN
            )

        uploaded_file = serializer.validated_data["file"]
        title = serializer.validated_data.get("title") or uploaded_file.name

        try:
            is_valid, reason = verify_document_with_groq(uploaded_file, doc_type)
            if not is_valid:
                return Response({"error": reason}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        uploaded_file.seek(0)
        with transaction.atomic():
            if doc_type == "POLICY":
                Document.objects.filter(
                    company=request.user.company,
                    doc_type="POLICY",
                    is_active=True
                ).update(is_active=False)
            else:
                Document.objects.filter(
                    company=request.user.company,
                    doc_type="CONTRACT",
                    uploaded_by=request.user,
                    is_active=True
                ).update(is_active=False)

            new_doc = serializer.save(
                company=request.user.company,
                uploaded_by=request.user,
                title=title,
                is_active=True,
                status="PROCESSING"
            )

            if doc_type == "CONTRACT":
                AuditSession.objects.filter(user=request.user).delete()
            else:
                AuditSession.objects.filter(company=request.user.company).delete()

            doc_id_str = str(new_doc.id)
            transaction.on_commit(lambda: process_document_task.delay(doc_id_str))

        return Response(DocumentSerializer(new_doc).data, status=status.HTTP_201_CREATED)


class DocumentCompareView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        question = request.data.get("question", "").strip()
        if not question:
            return Response(
                {"error": "Please provide a question."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company = request.user.company
        policy_doc = Document.objects.filter(
            company=company, doc_type="POLICY", is_active=True
        ).first()
        contract_doc = Document.objects.filter(
            company=company, doc_type="CONTRACT", uploaded_by=request.user, is_active=True
        ).first()

        if not policy_doc or not contract_doc:
            return Response(
                {"error": "Please upload both an active Company Policy and your Client Contract first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if policy_doc.status == "FAILED" or contract_doc.status == "FAILED":
            err = policy_doc.error_message or contract_doc.error_message or "Unknown indexing error."
            return Response(
                {"error": f"PDF processing failed: {err}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if policy_doc.status != "READY" or contract_doc.status != "READY":
            return Response(
                {"error": "Documents are still being indexed in the background. Please wait until both are ready."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session = get_or_create_active_session(request.user, policy_doc, contract_doc)

        recent_messages = list(session.messages.order_by('-created_at')[:6])[::-1]
        sliding_history = []
        for msg in recent_messages:
            if msg.sender == "USER":
                sliding_history.append({"role": "user", "content": msg.question})
            elif msg.response_data:
                if msg.response_data.get("response_type") == "CHAT":
                    sliding_history.append({
                        "role": "assistant",
                        "content": msg.response_data.get("message", "")
                    })
                else:
                    policy_det = msg.response_data.get("policy_reference", {}).get("details", "")
                    contract_det = msg.response_data.get("contract_reference", {}).get("details", "")
                    full_audit_text = (
                        f"Risk: {msg.response_data.get('risk_level', '')} | "
                        f"Summary: {msg.response_data.get('summary', '')} | "
                        f"Policy: {policy_det} | Contract: {contract_det}"
                    )
                    sliding_history.append({
                        "role": "assistant",
                        "content": full_audit_text
                    })

        user_display_name = (
            getattr(request.user, "full_name", "")
            or getattr(request.user, "first_name", "")
            or getattr(request.user, "username", "")
            or request.user.email.split("@")[0]
        ).strip()

        try:
            audit_result = run_compliance_audit(
                policy_doc,
                contract_doc,
                question,
                chat_history=sliding_history,
                user_name=user_display_name
            )

            with transaction.atomic():
                AuditMessage.objects.create(
                    session=session,
                    sender="USER",
                    question=question
                )
                AuditMessage.objects.create(
                    session=session,
                    sender="AI",
                    response_data=audit_result
                )
                if company:
                    CompanyDetails.objects.filter(id=company.id).update(
                        total_audits=F("total_audits") + 1
                    )

            return Response(audit_result, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Compliance audit failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class ClearAuditChatView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        AuditMessage.objects.filter(
            session__user=request.user,
            session__status="ACTIVE"
        ).delete()
        return Response({"message": "Chat cleared successfully."}, status=status.HTTP_200_OK)