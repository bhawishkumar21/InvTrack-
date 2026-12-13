"""Import every model module here so Alembic autogenerate sees the full metadata."""

from app.db.base import Base
from app.models.alerts import Alert, AlertEvaluation, AlertEvent, AlertRule
from app.models.audit import AuditLog
from app.models.idempotency import IdempotencyRecord
from app.models.identity import (
    AuthSession,
    Permission,
    Role,
    User,
    role_permissions,
    user_warehouses,
)
from app.models.inventory import InventoryBalance, InventoryMovement, PutawayLine, PutawayOperation
from app.models.master import (
    CrateType,
    Customer,
    PriceDecision,
    Product,
    ProductBarcode,
    ProductCategory,
    ProductGrade,
    ShelfLifeRule,
    Supplier,
    SupplierPrice,
)
from app.models.procurement import (
    DocumentSequence,
    GoodsReceipt,
    GoodsReceiptItem,
    PurchaseOrder,
    PurchaseOrderItem,
)
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.models.sales import (
    Dispatch,
    DispatchLine,
    PickingException,
    PickingTask,
    PickingTaskLine,
    SalesOrder,
    SalesOrderLine,
    StockReservation,
)
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.stock_ops import (
    StockAdjustment,
    StockCount,
    StockCountLine,
    StockTransfer,
    WastageRecord,
)
from app.models.sync import Device, SyncOperation
from app.models.warehouse import Warehouse, WarehouseLocation

__all__ = [
    "Alert",
    "AlertEvaluation",
    "AlertEvent",
    "AlertRule",
    "Dispatch",
    "DispatchLine",
    "PickingException",
    "PickingTask",
    "PickingTaskLine",
    "SalesOrder",
    "SalesOrderLine",
    "StockReservation",
    "StockAdjustment",
    "StockCount",
    "StockCountLine",
    "StockTransfer",
    "StockIssue",
    "StockReceipt",
    "WastageRecord",
    "Batch",
    "InspectionResult",
    "InventoryBalance",
    "InventoryMovement",
    "PutawayLine",
    "PutawayOperation",
    "QualityInspection",
    "AuditLog",
    "AuthSession",
    "Base",
    "CrateType",
    "Device",
    "DocumentSequence",
    "SyncOperation",
    "GoodsReceipt",
    "GoodsReceiptItem",
    "Customer",
    "IdempotencyRecord",
    "Permission",
    "PriceDecision",
    "Product",
    "ProductBarcode",
    "ProductCategory",
    "ProductGrade",
    "PurchaseOrder",
    "PurchaseOrderItem",
    "Role",
    "ShelfLifeRule",
    "Supplier",
    "SupplierPrice",
    "User",
    "Warehouse",
    "WarehouseLocation",
    "role_permissions",
    "user_warehouses",
]
