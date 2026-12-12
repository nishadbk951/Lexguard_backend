from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from .models import CompanyDetails, User
from .serializers import RegisterSerializer, EmployeeCreateSerializer, EmployeeSerializer


class RegisterView(APIView):
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            return Response(
                {"message": f"{user.company.name} registered successfully!"},
                status=status.HTTP_201_CREATED
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginView(APIView):
    def post(self, request):
        email_or_username = request.data.get('email', '').strip()
        password = request.data.get('password', '')

        if not email_or_username or not password:
            return Response(
                {"error": "Please enter both email and password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        user_obj = (
            User.objects.filter(email__iexact=email_or_username).first()
            or User.objects.filter(username__iexact=email_or_username).first()
        )

        if user_obj is not None and user_obj.check_password(password):
            if not user_obj.is_active:
                return Response(
                    {"error": "Your account has been suspended by your Company Admin."},
                    status=status.HTTP_403_FORBIDDEN
                )

            if user_obj.company and not user_obj.company.is_active and not user_obj.is_superuser:
                return Response(
                    {"error": "Your company workspace has been suspended. Please contact Lexguard support."},
                    status=status.HTTP_403_FORBIDDEN
                )

            refresh = RefreshToken.for_user(user_obj)
            effective_role = (
                "SUPER_ADMIN"
                if (user_obj.is_superuser or user_obj.role == "SUPER_ADMIN")
                else user_obj.role
            )

            return Response(
                {
                    "message": "Login successful!",
                    "access": str(refresh.access_token),
                    "refresh": str(refresh),
                    "full_name": user_obj.full_name or user_obj.username,
                    "email": user_obj.email,
                    "company_name": user_obj.company.name if user_obj.company else "Lexguard Platform",
                    "role": effective_role,
                },
                status=status.HTTP_200_OK
            )

        return Response(
            {"error": "Invalid email or password."},
            status=status.HTTP_401_UNAUTHORIZED
        )


class EmployeeManageView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != 'ADMIN':
            return Response({"error": "Only Company Admins can manage employees."}, status=status.HTTP_403_FORBIDDEN)

        employees = User.objects.filter(company=request.user.company, role='EMPLOYEE').order_by('-date_joined')
        serializer = EmployeeSerializer(employees, many=True)
        return Response({
            "max_limit": 3,
            "used_seats": employees.count(),
            "employees": serializer.data
        }, status=status.HTTP_200_OK)

    def post(self, request):
        if request.user.role != 'ADMIN':
            return Response({"error": "Only Company Admins can add employees."}, status=status.HTTP_403_FORBIDDEN)

        current_count = User.objects.filter(company=request.user.company, role='EMPLOYEE').count()
        if current_count >= 3:
            return Response(
                {"error": "Seat limit reached (Max 3 employees allowed). Remove an existing employee first."},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = EmployeeCreateSerializer(data=request.data, context={'request': request})
        if serializer.is_valid():
            emp = serializer.save()
            return Response(EmployeeSerializer(emp).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class EmployeeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_employee(self, request, emp_id):
        if request.user.role != 'ADMIN':
            return None
        return User.objects.filter(id=emp_id, company=request.user.company, role='EMPLOYEE').first()

    def patch(self, request, emp_id):
        emp = self.get_employee(request, emp_id)
        if not emp:
            return Response({"error": "Employee not found."}, status=status.HTTP_404_NOT_FOUND)

        if 'is_active' in request.data:
            emp.is_active = bool(request.data['is_active'])
        if request.data.get('password'):
            emp.set_password(request.data['password'])
        emp.save()

        return Response(EmployeeSerializer(emp).data, status=status.HTTP_200_OK)

    def delete(self, request, emp_id):
        emp = self.get_employee(request, emp_id)
        if not emp:
            return Response({"error": "Employee not found."}, status=status.HTTP_404_NOT_FOUND)

        emp.delete()
        return Response({"message": "Employee removed and seat freed."}, status=status.HTTP_200_OK)


class PlatformStatsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (request.user.is_superuser or request.user.role == 'SUPER_ADMIN'):
            return Response({"error": "Super Admin access required."}, status=status.HTTP_403_FORBIDDEN)

        companies = CompanyDetails.objects.prefetch_related('users').order_by('-created_at')

        company_list = []
        for c in companies:
            users = list(c.users.all())
            company_list.append({
                "id": str(c.id),
                "name": c.name,
                "is_active": c.is_active,
                "created_at": c.created_at,
                "admin_email": next((u.email for u in users if u.role == 'ADMIN'), "N/A"),
                "used_seats": sum(1 for u in users if u.role == 'EMPLOYEE'),
                "max_seats": 3,
                "audits_count": c.total_audits,
            })

        return Response({
            "total_companies": len(company_list),
            "active_companies": sum(1 for c in company_list if c["is_active"]),
            "total_active_users": User.objects.filter(is_active=True, is_superuser=False).count(),
            "total_admins": User.objects.filter(role='ADMIN').count(),
            "total_employees": User.objects.filter(role='EMPLOYEE').count(),
            "total_audits": sum(c.total_audits for c in companies),
            "companies": company_list,
        }, status=status.HTTP_200_OK)


class CompanyControlView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, company_id):
        if not (request.user.is_superuser or request.user.role == 'SUPER_ADMIN'):
            return Response({"error": "Super Admin access required."}, status=status.HTTP_403_FORBIDDEN)

        company = CompanyDetails.objects.filter(id=company_id).first()
        if not company:
            return Response({"error": "Company not found."}, status=status.HTTP_404_NOT_FOUND)

        if 'is_active' in request.data:
            company.is_active = bool(request.data['is_active'])
            company.save()

        return Response({
            "id": str(company.id),
            "name": company.name,
            "is_active": company.is_active,
        }, status=status.HTTP_200_OK)


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        current_password = request.data.get("current_password", "")
        new_password = request.data.get("new_password", "")

        if not current_password or not new_password:
            return Response(
                {"error": "Both current and new passwords are required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(new_password) < 6:
            return Response(
                {"error": "New password must be at least 6 characters."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not request.user.check_password(current_password):
            return Response(
                {"error": "Current password is incorrect."},
                status=status.HTTP_400_BAD_REQUEST
            )

        request.user.set_password(new_password)
        request.user.save()
        return Response(
            {"message": "Password updated successfully!"},
            status=status.HTTP_200_OK
        )