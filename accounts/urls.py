from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView
from .views import (
    RegisterView,
    LoginView,
    EmployeeManageView,
    EmployeeDetailView,
    PlatformStatsView,
    ChangePasswordView,
    CompanyControlView,
)

urlpatterns = [
    path('register/', RegisterView.as_view(), name='register'),
    path('login/', LoginView.as_view(), name='login'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token-refresh'),
    path('employees/', EmployeeManageView.as_view(), name='employee-manage'),
    path('employees/<uuid:emp_id>/', EmployeeDetailView.as_view(), name='employee-detail'),
    path('platform-stats/', PlatformStatsView.as_view(), name='platform-stats'),
    path('companies/<uuid:company_id>/', CompanyControlView.as_view(), name='company-control'),
    path('change-password/', ChangePasswordView.as_view(), name='change-password'),
]