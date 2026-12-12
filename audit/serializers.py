from rest_framework import serializers
from .models import Document

class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = ['id', 'title', 'doc_type', 'file', 'is_active', 'uploaded_at','status','error_message']
        read_only_fields = ['id', 'is_active', 'uploaded_at', 'status', 'error_message']

    def validate_file(self, value):
        if not value.name.lower().endswith('.pdf'):
            raise serializers.ValidationError("Only PDF files are allowed.")

        max_size = 10 * 1024 * 1024  
        if value.size > max_size:
            raise serializers.ValidationError("File size must not exceed 10MB.")

        return value