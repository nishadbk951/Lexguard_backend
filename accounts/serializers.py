from django.db import transaction
from rest_framework import serializers
from .models import CompanyDetails, User


class RegisterSerializer(serializers.Serializer):
    company_name = serializers.CharField(max_length=255)
    full_name = serializers.CharField(max_length=255)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=6)

    def validate_email(self, value):
        clean_email = value.strip().lower()
        if User.objects.filter(email__iexact=clean_email).exists():
            raise serializers.ValidationError("Email already registered!")
        return clean_email

    def create(self, validated_data):
        with transaction.atomic():
            company = CompanyDetails.objects.create(
                name=validated_data['company_name']
            )
            user = User.objects.create_user(
                username=validated_data['email'],
                email=validated_data['email'],
                password=validated_data['password'],
                full_name=validated_data['full_name'],
                company=company,
                role='ADMIN'
            )
        return user


class EmployeeCreateSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=255)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=6)

    def validate_email(self, value):
        clean_email = value.strip().lower()
        if User.objects.filter(email__iexact=clean_email).exists():
            raise serializers.ValidationError("This email is already in use.")
        return clean_email

    def create(self, validated_data):
        admin_user = self.context['request'].user
        return User.objects.create_user(
            username=validated_data['email'],
            email=validated_data['email'],
            password=validated_data['password'],
            full_name=validated_data['full_name'],
            company=admin_user.company,
            role='EMPLOYEE',
            is_active=True
        )


class EmployeeSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'full_name', 'email', 'role', 'is_active', 'date_joined']