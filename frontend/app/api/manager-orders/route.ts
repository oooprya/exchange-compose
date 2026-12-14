export async function GET() {
    const baseUrl = process.env.NEXT_BACKEND_URL ?? 'http://api:8000';
    const apiKey = process.env.NEXT_API_KEY;

    if (!baseUrl || !apiKey) {
        return Response.json({ success: false, error: 'API settings missing' }, { status: 500 });
    }

    const response = await fetch(`${baseUrl}/api/manager-orders/`, {
        headers: { Authorization: `ApiKey ${apiKey}` },
        cache: 'no-store',
    });

    return Response.json(await response.json(), { status: response.status });
}
