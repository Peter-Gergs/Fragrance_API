from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework import status
from payment.utils import create_cashier_payment
from product.models import ProductVariant
from product.models import Product
from .serializer import OrderSerializer, OrderItemsSerializer
from .models import Order, OrderItem, ShippingSetting
from .serializer import ShippingSettingSerializer
from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Order, PaymentStatus

# Create your views here.


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_orders(request):
    orders = Order.objects.filter(user=request.user)
    serializer = OrderSerializer(orders, many=True)
    return Response({"order": serializer.data})


@api_view(["GET"])
def get_shipping(request):
    # جلب جميع الكائنات من موديل ShippingSetting
    shipping_settings = ShippingSetting.objects.all()

    # استخدام Serializer لتحويل الـ QuerySet إلى JSON
    serializer = ShippingSettingSerializer(shipping_settings, many=True)

    # إرجاع قائمة الـ JSON
    return Response(serializer.data)


@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsAdminUser])
def process_order(request, pk):
    order = get_object_or_404(Order, id=pk)
    order.order_status = request.data["status"]
    order.save()

    serializer = OrderSerializer(order, many=False)
    return Response({"order": serializer.data})


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def delete_order(request, pk):
    order = get_object_or_404(Order, id=pk)
    order.delete()

    return Response({"details": "order deleted successfully"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_order(request, pk):
    order = get_object_or_404(Order, id=pk)
    serializer = OrderSerializer(order, many=False)
    return Response({"order": serializer.data})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def new_order(request):
    user = request.user
    data = request.data
    order_items = data.get("order_items", [])

    if not order_items:
        return Response(
            {"error": "No Order Received"}, status=status.HTTP_400_BAD_REQUEST
        )

    total_amount = sum(item["price"] * item["quantity"] for item in order_items)

    # 1. Create Order
    order = Order.objects.create(
        user=user,
        customer_phone=data["customer_phone"],
        governorate=data["governorate"],
        city=data["city"],
        street=data["street"],
        total_amount=total_amount,
    )

    for i in order_items:
        variant = ProductVariant.objects.select_related("product").get(id=i["variant"])

        if i["quantity"] > variant.stock:
            return Response(
                {
                    "error": f"Not enough stock for {variant.product.name} ({variant.size_ml}ml)"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # السعر الحقيقي من الـ Variant
        price = variant.price - (variant.discount or 0)

        OrderItem.objects.create(
            order=order,
            product=variant.product,
            variant=variant,
            name=variant.product.name,
            quantity=i["quantity"],
            price=price,
        )

        # خصم المخزون
        variant.stock -= i["quantity"]
        variant.save()

    # Final response to frontend
    return Response(
        {
            "message": "Order created. Redirect to OPay to pay.",
            "order_id": order.id,
        }
    )


@api_view(["GET"])
def get_receipt(request):
    token = request.query_params.get("token", "")

    if len(token) != 64 or not all(c in "0123456789abcdef" for c in token):
        return Response({"error": "Invalid receipt token"}, status=400)

    order = get_object_or_404(
        Order.objects.prefetch_related("orderitems__variant"), receipt_token=token
    )

    order_items = list(order.orderitems.all())

    items = [
        {
            "name": item.name,
            "size_ml": (item.variant.size_ml if item.variant else None),
            "quantity": item.quantity,
            "unit_price": str(item.price),
            "line_total": str(item.price * item.quantity),
        }
        for item in order_items
    ]

    subtotal = sum(
        (item.price * item.quantity for item in order_items), Decimal("0.00")
    )

    total = Decimal(str(order.total_amount))
    stored_paid = order.amount_paid or Decimal("0.00")

    # Legacy compatibility:
    # Only valid if PAID means the entire order
    # including shipping was paid online.
    if order.payment_status == PaymentStatus.PAID:
        amount_paid = total
    else:
        amount_paid = stored_paid

    amount_due = max(Decimal("0.00"), total - amount_paid)

    return Response(
        {
            "order_id": order.pk,
            "created_at": order.created_at,
            "payment_status": order.payment_status,
            "payment_method": order.payment_method,
            "items": items,
            "subtotal": str(subtotal),
            "discount": str(order.discount_amount),
            "offers": order.applied_offers,
            "shipping": str(order.shipping_cost),
            "total": str(total),
            "amount_paid": str(amount_paid),
            "amount_due": str(amount_due),
        }
    )
