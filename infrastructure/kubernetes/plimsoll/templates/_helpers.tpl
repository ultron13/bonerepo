{{- define "plimsoll.labels" -}}
app.kubernetes.io/name: plimsoll
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "plimsoll.env" -}}
- name: PLIMSOLL_ENVIRONMENT
  value: production
- name: PLIMSOLL_DATABASE_URL
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: databaseUrl }
- name: PLIMSOLL_REDIS_URL
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: redisUrl }
- name: PLIMSOLL_JWT_SECRET
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: jwtSecret }
- name: PLIMSOLL_CREDENTIAL_KEY
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: credentialKey }
{{- /* Present only during a key rotation. optional, so the pod starts
       without it rather than crash-looping when it is absent. */}}
- name: PLIMSOLL_CREDENTIAL_KEYS_RETIRED
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: credentialKeysRetired, optional: true }
- name: PLIMSOLL_S3_ENDPOINT
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: s3Endpoint }
- name: PLIMSOLL_S3_ACCESS_KEY
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: s3AccessKey }
- name: PLIMSOLL_S3_SECRET_KEY
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: s3SecretKey }
- name: PLIMSOLL_S3_BUCKET
  value: {{ .Values.config.s3Bucket | quote }}
- name: PLIMSOLL_S3_REGION
  value: {{ .Values.config.s3Region | quote }}
- name: PLIMSOLL_S3_PUBLIC_ENDPOINT
  value: {{ .Values.config.s3PublicEndpoint | quote }}
- name: PLIMSOLL_ARTIFACT_RETENTION_DAYS
  value: {{ .Values.config.artifactRetentionDays | quote }}
- name: PLIMSOLL_GIT_ALLOWED_HOSTS
  value: {{ .Values.config.gitAllowedHosts | quote }}
- name: PLIMSOLL_RESULT_EXPORT_ALLOW_PRIVATE_ADDRESSES
  value: {{ .Values.config.resultExportAllowPrivateAddresses | quote }}
- name: PLIMSOLL_WEBHOOK_ALLOW_PRIVATE_ADDRESSES
  value: {{ .Values.config.webhookAllowPrivateAddresses | quote }}
- name: PLIMSOLL_TRUST_PROXY_HEADERS
  value: {{ and .Values.ingress.enabled .Values.config.trustProxyHeaders | quote }}
- name: PLIMSOLL_PUBLIC_API_URL
  value: {{ include "plimsoll.publicUrl" . | quote }}
- name: PLIMSOLL_PUBLIC_WEB_URL
  value: {{ include "plimsoll.publicUrl" . | quote }}
- name: PLIMSOLL_CORS_ORIGINS
  value: {{ include "plimsoll.publicUrl" . | quote }}
{{- /* Creates organisations. Without it the route refuses, so a new install
       needs it once, for its first. */}}
- name: PLIMSOLL_INSTANCE_TOKEN
  valueFrom:
    secretKeyRef: { name: {{ .Values.existingSecret }}, key: instanceToken, optional: true }
{{- end -}}

{{- define "plimsoll.publicUrl" -}}
{{- if .Values.ingress.enabled -}}
{{ if .Values.ingress.tls.enabled }}https{{ else }}http{{ end }}://{{ .Values.ingress.host }}
{{- else -}}
http://localhost:3000
{{- end -}}
{{- end -}}

{{- define "plimsoll.podSecurity" -}}
# A release called plimsoll would otherwise have PLIMSOLL_API_PORT and friends
# injected, under the prefix the settings are read from.
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  fsGroup: 10001
  seccompProfile: { type: RuntimeDefault }
{{- end -}}

{{- define "plimsoll.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: { drop: ["ALL"] }
{{- end -}}
