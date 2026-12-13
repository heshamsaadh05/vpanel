<?php

declare(strict_types=1);

require dirname(__DIR__, 2) . '/vendor/autoload.php';
require dirname(__DIR__) . '/integrations/ResellerCenterMadarClient.php';

use GuzzleHttp\Client;
use ResellerCenter\Madar\ResellerCenterMadarClient;

$baseUrl = rtrim((string) getenv('MADAR_BASE_URL'), '/');
$apiKey = (string) getenv('MADAR_INTEGRATION_KEY');
if ($baseUrl === '' || $apiKey === '') {
    fwrite(STDERR, "Set MADAR_BASE_URL and MADAR_INTEGRATION_KEY first.\n");
    exit(2);
}

$client = new Client();
$madar = new ResellerCenterMadarClient($client, $baseUrl, $apiKey);
$suffix = bin2hex(random_bytes(6));
$licenseId = 'smoke-' . $suffix;
$serverId = 'node-' . $suffix;
$issueId = 'issue-' . $suffix;

function expectStatus(Client $http, string $url, array $body, int $expected, ?string $apiKey = null): array
{
    $headers = ['Accept' => 'application/json'];
    if ($apiKey !== null) {
        $headers['Authorization'] = 'Bearer ' . $apiKey;
    }
    $response = $http->request('POST', $url, [
        'headers' => $headers,
        'json' => $body,
        'allow_redirects' => false,
        'http_errors' => false,
        'timeout' => 10,
        'connect_timeout' => 4,
    ]);
    $status = $response->getStatusCode();
    if ($status !== $expected) {
        throw new RuntimeException("Expected HTTP {$expected}, received {$status}.");
    }

    $data = json_decode((string) $response->getBody(), true, 32, JSON_THROW_ON_ERROR);
    echo "PASS HTTP {$status}\n";

    return $data;
}

$issue = [
    'command_id' => $issueId,
    'action' => 'issue',
    'license_id' => $licenseId,
    'server_id' => $serverId,
    'days' => 30,
];
$issued = $madar->command($issueId, 'issue', $licenseId, $serverId, 30);
expectStatus($client, $baseUrl . '/api/integration/commands', $issue, 200, $apiKey);
$validation = $madar->validate($licenseId, $serverId);
if (($validation['valid'] ?? false) !== true) {
    throw new RuntimeException('The ResellerCenter client did not validate the issued synthetic license.');
}
$beforeRenewal = $issued['claims']['expires_at'];
$renewalId = 'renew-' . $suffix;
$renewed = $madar->command($renewalId, 'renew', $licenseId);
if ($renewed['claims']['expires_at'] !== $beforeRenewal + 30 * 86400) {
    throw new RuntimeException('Renewal did not extend the license by the requested term.');
}
echo "PASS PHP Guzzle issue and renewal\n";

$madar->command('suspend-' . $suffix, 'suspend', $licenseId);
expectStatus($client, $baseUrl . '/api/licenses/validate', [
    'license_id' => $licenseId,
    'server_id' => $serverId,
], 403);
if (($madar->validate($licenseId, $serverId)['valid'] ?? true) !== false) {
    throw new RuntimeException('The ResellerCenter client accepted a suspended synthetic license.');
}

$madar->command('unsuspend-' . $suffix, 'unsuspend', $licenseId);
expectStatus($client, $baseUrl . '/api/licenses/validate', [
    'license_id' => $licenseId,
    'server_id' => $serverId,
], 200);
if (($madar->validate($licenseId, $serverId)['valid'] ?? false) !== true) {
    throw new RuntimeException('The ResellerCenter client did not accept the reactivated license.');
}
expectStatus($client, $baseUrl . '/api/licenses/validate', [
    'license_id' => $licenseId,
    'server_id' => 'wrong-' . $suffix,
], 404);

echo "PASS ResellerCenter client workflow\n";
