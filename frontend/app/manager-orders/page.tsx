import Link from 'next/link';

type ManagerOrderItem = {
    id: number;
    order_type: string;
    currency: string;
    amount_currency: string;
    rate: string;
    bonus_percent: string;
};

type ManagerOrder = {
    id: number;
    status: string;
    source_text: string;
    created_at: string;
    items: ManagerOrderItem[];
};

async function getOrders(): Promise<ManagerOrder[]> {
    const response = await fetch(`${process.env.NEXT_SITE_URL ?? 'http://localhost:3000'}/api/manager-orders`, {
        cache: 'no-store',
    }).catch(() => null);

    if (!response?.ok) return [];
    const data = await response.json();
    return data.orders ?? [];
}

export default async function ManagerOrdersPage() {
    const orders = await getOrders();

    return (
        <main style={{ maxWidth: 1100, margin: '0 auto', padding: '32px 20px' }}>
            <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 24 }}>
                <h1 style={{ margin: 0, fontSize: 28 }}>Заказы менеджеров</h1>
                <Link href="/" style={{ color: '#111827' }}>На главную</Link>
            </header>

            {orders.length === 0 ? (
                <p>Предварительных и активных заказов пока нет.</p>
            ) : (
                <div style={{ display: 'grid', gap: 12 }}>
                    {orders.map((order) => (
                        <section key={order.id} style={{ border: '1px solid #d1d5db', borderRadius: 8, padding: 16 }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16 }}>
                                <strong>Заказ #{order.id}</strong>
                                <span>{order.status}</span>
                            </div>
                            <p style={{ color: '#4b5563', whiteSpace: 'pre-wrap' }}>{order.source_text}</p>
                            <div style={{ display: 'grid', gap: 6 }}>
                                {order.items.map((item) => (
                                    <div key={item.id} style={{ display: 'grid', gridTemplateColumns: '90px 1fr 100px 90px', gap: 8 }}>
                                        <span>{item.order_type}</span>
                                        <span>{item.amount_currency} {item.currency}</span>
                                        <span>курс {item.rate}</span>
                                        <span>бонус {item.bonus_percent}%</span>
                                    </div>
                                ))}
                            </div>
                        </section>
                    ))}
                </div>
            )}
        </main>
    );
}
