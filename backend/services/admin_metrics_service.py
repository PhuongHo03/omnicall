from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from backend.configs.settings import Settings, get_settings
from backend.dtos.admin_dto import (
    AdminMetricResponse,
    AdminMetricsCacheResponse,
    AdminMetricsResponse,
    AdminMetricsSummaryResponse,
    AdminMetricsTargetResponse,
    AdminMetricSeriesResponse,
)
from backend.providers.cache_provider import CacheProviderError, JsonCacheProvider, get_json_cache_provider
from backend.providers.prometheus_provider import (
    PrometheusProvider,
    PrometheusProviderError,
    PrometheusSeries,
    PrometheusTarget,
    get_prometheus_provider,
)
from backend.repositories.auth_repository import AuditEventRepository


METRIC_QUERIES = [
    {
        "name": "backend_request_rate",
        "label": "Backend request rate",
        "category": "backend",
        "unit": "req/s",
        "query": "sum by (method, path, status) (rate(omnicall_http_requests_total[5m]))",
    },
    {
        "name": "backend_p95_latency",
        "label": "Backend p95 latency",
        "category": "backend",
        "unit": "s",
        "query": "histogram_quantile(0.95, sum by (le, method, path) (rate(omnicall_http_request_duration_seconds_bucket[5m])))",
    },
    {
        "name": "meetings_by_status",
        "label": "Meetings by status",
        "category": "application",
        "unit": "count",
        "query": "sum by (status) (omnicall_meetings_total)",
    },
    {
        "name": "chat_messages_by_role",
        "label": "Chat messages by role",
        "category": "application",
        "unit": "count",
        "query": "sum by (role) (omnicall_chat_messages_total)",
    },
    {
        "name": "container_cpu",
        "label": "Container CPU",
        "category": "containers",
        "unit": "cores",
        "query": 'omnicall_docker_container_cpu_cores{compose_project="omnicall"}',
    },
    {
        "name": "container_memory",
        "label": "Container memory",
        "category": "containers",
        "unit": "bytes",
        "query": 'omnicall_docker_container_memory_working_set_bytes{compose_project="omnicall"}',
    },
    {
        "name": "postgres_connection_states",
        "label": "PostgreSQL connection states",
        "category": "database",
        "unit": "count",
        "query": 'sum by (state) (pg_stat_activity_count{state=~"active|idle|idle in transaction"})',
    },
    {
        "name": "postgres_db_size",
        "label": "PostgreSQL database size",
        "category": "database",
        "unit": "bytes",
        "query": 'sum by (datname) (pg_database_size_bytes{datname!~"template0|template1|postgres"})',
    },
    {
        "name": "redis_memory",
        "label": "Redis memory used",
        "category": "cache",
        "unit": "bytes",
        "query": "redis_memory_used_bytes",
    },
    {
        "name": "redis_connected_clients",
        "label": "Redis connected clients",
        "category": "cache",
        "unit": "count",
        "query": "redis_connected_clients",
    },
    {
        "name": "rabbitmq_queue_messages",
        "label": "RabbitMQ queued messages",
        "category": "queue",
        "unit": "count",
        "query": "sum by (queue) (rabbitmq_queue_messages)",
    },
    {
        "name": "rabbitmq_consumers",
        "label": "RabbitMQ consumers",
        "category": "queue",
        "unit": "count",
        "query": "sum(rabbitmq_consumers)",
    },
    {
        "name": "chat_worker_backlog",
        "label": "Chat worker backlog",
        "category": "queue",
        "unit": "count",
        "query": 'sum(rabbitmq_queue_messages{queue="chat-processing"})',
    },
    {
        "name": "chat_worker_consumers",
        "label": "Healthy chat worker consumers",
        "category": "queue",
        "unit": "count",
        "query": 'sum(rabbitmq_queue_consumers{queue="chat-processing"})',
    },
    {
        "name": "minio_capacity_usable",
        "label": "MinIO usable capacity",
        "category": "storage",
        "unit": "bytes",
        "query": "minio_cluster_capacity_usable_total_bytes",
    },
    {
        "name": "minio_usage_used",
        "label": "MinIO used capacity",
        "category": "storage",
        "unit": "bytes",
        "query": "minio_cluster_usage_total_bytes",
    },
    {
        "name": "etcd_db_size",
        "label": "etcd database size",
        "category": "vector",
        "unit": "bytes",
        "query": "etcd_mvcc_db_total_size_in_bytes",
    },
    {
        "name": "milvus_requests",
        "label": "Milvus request rate",
        "category": "vector",
        "unit": "req/s",
        "query": "sum(rate(milvus_proxy_req_count[5m]))",
    },
    {
        "name": "milvus_collections",
        "label": "Milvus collections",
        "category": "vector",
        "unit": "count",
        "query": "sum(milvus_rootcoord_collection_num)",
    },
    {
        "name": "milvus_stored_rows",
        "label": "Milvus stored rows",
        "category": "vector",
        "unit": "count",
        "query": "sum(milvus_datacoord_stored_rows_num)",
    },
    {
        "name": "nginx_connections",
        "label": "NGINX active connections",
        "category": "gateway",
        "unit": "count",
        "query": "nginx_connections_active",
    },
]


class AdminMetricsService:
    def __init__(
        self,
        *,
        session: Session | None = None,
        prometheus_provider: PrometheusProvider | None = None,
        cache_provider: JsonCacheProvider | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.prometheus_provider = prometheus_provider or get_prometheus_provider()
        self.cache_provider = cache_provider or get_json_cache_provider()

    def get_metrics(self, *, user_id: str | None = None) -> AdminMetricsResponse:
        cached = self._read_cache()
        if cached is not None:
            cached["cache"] = {
                "hit": True,
                "key": self.settings.admin_metrics_cache_key,
                "ttl_seconds": self.settings.admin_metrics_cache_ttl_seconds,
            }
            response = AdminMetricsResponse.model_validate(cached)
            self._record_access(user_id)
            return response

        response = self._build_response(cache_hit=False)
        self._write_cache(response)
        self._record_access(user_id)
        return response

    def _record_access(self, user_id: str | None) -> None:
        if self.session is None or user_id is None:
            return
        AuditEventRepository(self.session).create(
            event_type="admin.metrics.access",
            outcome="success",
            user_id=user_id,
            resource_type="admin_metrics",
        )
        self.session.commit()

    def _build_response(self, *, cache_hit: bool) -> AdminMetricsResponse:
        targets = self._load_targets()
        metrics = [self._load_metric(definition) for definition in METRIC_QUERIES]
        healthy_targets = sum(1 for target in targets if target.health == "up")
        degraded_targets = max(0, len(targets) - healthy_targets)
        status = "healthy" if targets and degraded_targets == 0 else "degraded"
        if not targets:
            status = "unavailable"
        return AdminMetricsResponse(
            generated_at=datetime.now(UTC),
            cache=AdminMetricsCacheResponse(
                hit=cache_hit,
                key=self.settings.admin_metrics_cache_key,
                ttl_seconds=self.settings.admin_metrics_cache_ttl_seconds,
            ),
            summary=AdminMetricsSummaryResponse(
                status=status,
                healthy_targets=healthy_targets,
                total_targets=len(targets),
                degraded_targets=degraded_targets,
            ),
            targets=[_target_response(target) for target in targets],
            metrics=metrics,
        )

    def _load_targets(self) -> list[PrometheusTarget]:
        try:
            return self.prometheus_provider.active_targets()
        except PrometheusProviderError:
            return []

    def _load_metric(self, definition: dict[str, str]) -> AdminMetricResponse:
        try:
            series = self.prometheus_provider.query(definition["query"])
            status = "ok" if series else "no_data"
        except PrometheusProviderError:
            series = []
            status = "unavailable"
        return AdminMetricResponse(
            name=definition["name"],
            label=definition["label"],
            category=definition["category"],
            unit=definition["unit"],
            query=definition["query"],
            status=status,
            series=[_series_response(item) for item in series],
        )

    def _read_cache(self) -> dict[str, Any] | None:
        try:
            return self.cache_provider.get_json(self.settings.admin_metrics_cache_key)
        except CacheProviderError:
            return None

    def _write_cache(self, response: AdminMetricsResponse) -> None:
        payload = response.model_dump(mode="json")
        payload["cache"]["hit"] = False
        try:
            self.cache_provider.set_json(
                self.settings.admin_metrics_cache_key,
                payload,
                self.settings.admin_metrics_cache_ttl_seconds,
            )
        except CacheProviderError:
            return


def _series_response(series: PrometheusSeries) -> AdminMetricSeriesResponse:
    return AdminMetricSeriesResponse(labels=series.labels, value=series.value)


def _target_response(target: PrometheusTarget) -> AdminMetricsTargetResponse:
    return AdminMetricsTargetResponse(
        job=target.job,
        instance=target.instance,
        health=target.health,
        scrape_url=target.scrape_url,
        last_scrape=target.last_scrape,
        last_error=target.last_error,
    )
