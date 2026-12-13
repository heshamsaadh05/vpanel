<?php

declare(strict_types=1);

namespace ResellerCenter\Madar;

use GuzzleHttp\ClientInterface;
use RuntimeException;

/** Client for Madar's own product lifecycle API. */
final class ResellerCenterMadarClient
{
    public function __construct(
        private ClientInterface $http,
        private string $endpoint,
        private string $apiKey
    ) {
        $scheme = parse_url($endpoint, PHP_URL_SCHEME);
        $host = parse_url($endpoint, PHP_URL_HOST);
        $local = $scheme === 'http' && in_array($host, ['127.0.0.1', 'localhost'], true);
        if ($scheme !== 'https' && !$local) {
            throw new RuntimeException('The Madar integration endpoint requires HTTPS.');
        }
    }

    public function command(
        string $commandId,
        string $action,
        string $licenseId,
        string $serverId = '',
        int $days = 30
    ): array {
        $response = $this->http->request('POST', rtrim($this->endpoint, '/') . '/api/integration/commands', [
            'headers' => ['Authorization' => 'Bearer ' . $this->apiKey, 'Accept' => 'application/json'],
            'json' => [
                'command_id' => $commandId,
                'action' => $action,
                'license_id' => $licenseId,
                'server_id' => $serverId,
                'days' => $days,
            ],
            'timeout' => 15,
            'connect_timeout' => 5,
            'allow_redirects' => false,
            'http_errors' => false,
        ]);

        $body = json_decode((string) $response->getBody(), true, 32, JSON_THROW_ON_ERROR);
        if ($response->getStatusCode() !== 200) {
            throw new RuntimeException('Madar command failed with HTTP ' . $response->getStatusCode());
        }

        return $body;
    }

    public function validate(string $licenseId, string $serverId): array
    {
        $response = $this->http->request('POST', rtrim($this->endpoint, '/') . '/api/licenses/validate', [
            'headers' => ['Accept' => 'application/json'],
            'json' => ['license_id' => $licenseId, 'server_id' => $serverId],
            'timeout' => 15,
            'connect_timeout' => 5,
            'allow_redirects' => false,
            'http_errors' => false,
        ]);

        if (!in_array($response->getStatusCode(), [200, 403, 404], true)) {
            throw new RuntimeException('Madar validation failed with HTTP ' . $response->getStatusCode());
        }

        return json_decode((string) $response->getBody(), true, 32, JSON_THROW_ON_ERROR);
    }
}
