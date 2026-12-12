from django.urls import path
from .views import DocumentUploadView,DocumentCompareView,ClearAuditChatView

urlpatterns = [
    path("upload/", DocumentUploadView.as_view(), name='upload'),
    path("compare/", DocumentCompareView.as_view(), name="compare"),
    path("clear-chat/", ClearAuditChatView.as_view(), name="clear-audit-chat"),
]


